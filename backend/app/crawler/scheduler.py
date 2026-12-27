"""Async crawl scheduler coordinating frontier, robots.txt cache, fetcher, and indexing hook."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx

from app.crawler.feed_parser import discover_feed_urls, parse_feed_xml
from app.crawler.fetcher import FetchError, FetchResult, SafeHttpFetcher
from app.crawler.js_renderer import IsolatedJsRendererClient, JsRendererError, looks_like_js_shell
from app.crawler.policies import CrawlPolicy, is_domain_permitted
from app.crawler.robots import RobotsPolicy, extract_meta_robots_directives, parse_robots_txt
from app.crawler.sitemap import parse_sitemap_xml
from app.crawler.url_frontier import UrlFrontier
from app.crawler.url_normalizer import extract_host, normalize_url
from app.database.models import CrawlAttempt
from app.database.repositories import CrawlJobRepository, DocumentRepository, DomainRepository
from app.database.session import DatabaseManager
from app.security.network_safety import DNSResolver, UnsafeTargetError, validate_url_target

logger = logging.getLogger(__name__)

PageIngestCallback = Callable[[FetchResult, int], Awaitable[list[str]]]
RobotsCacheKey = tuple[str, str, int]


def _normalize_port(scheme: str, port: int | None) -> int:
    if port is not None:
        return port
    return 443 if scheme == "https" else 80


class CrawlerEngine:
    """Responsible crawl orchestrator with domain rate intervals and clean cancellation."""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        user_agent: str,
        policy: CrawlPolicy,
        resolver: DNSResolver | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        js_renderer: IsolatedJsRendererClient | None = None,
    ) -> None:
        self.db = db
        self.user_agent = user_agent
        self.policy = policy
        self.resolver = resolver
        self.transport = transport
        self.js_renderer = js_renderer
        self._robots_cache: dict[RobotsCacheKey, RobotsPolicy] = {}

    async def _get_robots_policy(
        self,
        fetcher: SafeHttpFetcher,
        scheme: str,
        host: str,
        port: int | None,
    ) -> tuple[RobotsPolicy, int]:
        """Load cached robots.txt from memory/DB or fetch freshly without poisoning 5xx failures."""
        cache_key: RobotsCacheKey = (scheme, host, _normalize_port(scheme, port))
        with self.db.session() as session:
            domain_repo = DomainRepository(session)
            domain = domain_repo.get_or_create(host)
            domain_id = domain.id
            fetched_at = domain.robots_fetched_at
            fetched_utc = (
                fetched_at.astimezone(UTC)
                if (fetched_at is not None and fetched_at.tzinfo is not None)
                else (fetched_at.replace(tzinfo=UTC) if fetched_at is not None else None)
            )
            fresh_cache = (
                cache_key not in self._robots_cache
                and fetched_utc is not None
                and fetched_utc > datetime.now(UTC) - timedelta(hours=24)
            )
            if fresh_cache and domain.robots_txt is not None:
                cached_policy = parse_robots_txt(domain.robots_txt, self.user_agent)
                self._robots_cache[cache_key] = cached_policy
                return cached_policy, domain_id

        if cache_key in self._robots_cache:
            return self._robots_cache[cache_key], domain_id

        if not self.policy.respect_robots:
            policy = RobotsPolicy()
            self._robots_cache[cache_key] = policy
            return policy, domain_id

        status_code, robots_text = await fetcher.fetch_robots_txt(scheme, host, port)
        transient_failure = status_code == 0 or status_code == 429 or status_code >= 500
        if status_code in {401, 403}:
            # Treat unauthorized robots.txt strictly as disallow all
            robots_text = "User-agent: *\nDisallow: /"
        elif transient_failure:
            # Fail-closed on transient robots.txt errors without poisoning DB cache for 24h
            return parse_robots_txt("User-agent: *\nDisallow: /", self.user_agent), domain_id
        elif status_code >= 400:
            robots_text = ""

        parsed = parse_robots_txt(robots_text, self.user_agent)
        self._robots_cache[cache_key] = parsed

        with self.db.session() as session:
            domain_repo = DomainRepository(session)
            domain = domain_repo.get_or_create(host)
            domain_repo.update_robots_cache(domain, robots_text, parsed.crawl_delay)
            domain_id = domain.id

        return parsed, domain_id

    async def _discover_from_sitemaps(
        self,
        *,
        fetcher: SafeHttpFetcher,
        frontier: UrlFrontier,
        sitemap_urls: list[str],
        origin_host: str,
        origin_robots: RobotsPolicy,
        delay_seconds: float,
    ) -> int:
        """Discover permitted URLs from robots.txt Sitemap directives with politeness checks."""
        if not sitemap_urls or self.policy.max_depth < 1:
            return 0
        enqueue_cap = max(self.policy.max_pages * 4, 50)
        discovered = 0
        nested_queue: list[str] = []

        def _sitemap_host_allowed(host: str) -> bool:
            if host == origin_host:
                return is_domain_permitted(host, self.policy)
            return bool(self.policy.allowed_domains) and is_domain_permitted(host, self.policy)

        fetched_any = False
        for sm_url in sitemap_urls[:3]:
            try:
                norm_sm = normalize_url(sm_url)
                sm_parts = urlsplit(norm_sm)
                sm_host = extract_host(norm_sm)
                if not _sitemap_host_allowed(sm_host):
                    continue
            except ValueError:
                continue
            sm_robots = (
                origin_robots
                if sm_host == origin_host
                else (
                    await self._get_robots_policy(fetcher, sm_parts.scheme, sm_host, sm_parts.port)
                )[0]
            )
            if self.policy.respect_robots and not sm_robots.can_fetch(norm_sm):
                continue
            if fetched_any and delay_seconds > 0:
                await asyncio.sleep(min(delay_seconds, 2.0))
            fetched_any = True
            xml_text = await fetcher.fetch_sitemap_xml(norm_sm)
            frontier.delay_host(sm_host, delay_seconds)
            if not xml_text:
                continue
            parsed = parse_sitemap_xml(xml_text, max_urls=enqueue_cap)
            nested_queue.extend(parsed.nested_sitemaps[:3])
            discovered += self._enqueue_sitemap_pages(
                frontier, parsed.page_urls, enqueue_cap=enqueue_cap, origin_host=origin_host
            )
            if frontier.seen_count >= enqueue_cap:
                return discovered

        for child_url in nested_queue[:3]:
            if frontier.seen_count >= enqueue_cap:
                break
            try:
                norm_child = normalize_url(child_url)
                child_parts = urlsplit(norm_child)
                child_host = extract_host(norm_child)
                if not _sitemap_host_allowed(child_host):
                    continue
            except ValueError:
                continue
            child_robots = (
                origin_robots
                if child_host == origin_host
                else (
                    await self._get_robots_policy(
                        fetcher, child_parts.scheme, child_host, child_parts.port
                    )
                )[0]
            )
            if self.policy.respect_robots and not child_robots.can_fetch(norm_child):
                continue
            if delay_seconds > 0:
                await asyncio.sleep(min(delay_seconds, 2.0))
            xml_text = await fetcher.fetch_sitemap_xml(norm_child)
            frontier.delay_host(child_host, delay_seconds)
            if not xml_text:
                continue
            parsed = parse_sitemap_xml(xml_text, max_urls=enqueue_cap)
            discovered += self._enqueue_sitemap_pages(
                frontier, parsed.page_urls, enqueue_cap=enqueue_cap, origin_host=origin_host
            )
        return discovered

    def _enqueue_sitemap_pages(
        self,
        frontier: UrlFrontier,
        page_urls: tuple[str, ...],
        *,
        enqueue_cap: int,
        origin_host: str,
    ) -> int:
        added = 0
        for raw_url in page_urls:
            if frontier.seen_count >= enqueue_cap:
                break
            try:
                norm = normalize_url(raw_url)
                link_host = extract_host(norm)
            except ValueError:
                continue
            if (link_host == origin_host or is_domain_permitted(link_host, self.policy)) and (
                frontier.enqueue(raw_url, norm, depth=1)
            ):
                added += 1
        return added

    async def _discover_from_feeds(
        self,
        *,
        fetcher: SafeHttpFetcher,
        frontier: UrlFrontier,
        feed_urls: list[str],
        origin_host: str,
        origin_robots: RobotsPolicy,
        delay_seconds: float,
        enqueue_cap: int,
        next_depth: int,
    ) -> int:
        """Fetch RSS/Atom feeds responsibly and enqueue permitted article URLs."""
        if not feed_urls or self.policy.max_depth < 1:
            return 0
        discovered = 0
        for feed_url in feed_urls[:3]:
            if frontier.seen_count >= enqueue_cap:
                break
            try:
                norm_feed = normalize_url(feed_url)
                feed_parts = urlsplit(norm_feed)
                feed_host = extract_host(norm_feed)
                if not is_domain_permitted(feed_host, self.policy):
                    continue
                if feed_host != origin_host and not self.policy.allowed_domains:
                    continue
            except ValueError:
                continue
            feed_robots = (
                origin_robots
                if feed_host == origin_host
                else (
                    await self._get_robots_policy(
                        fetcher, feed_parts.scheme, feed_host, feed_parts.port
                    )
                )[0]
            )
            if self.policy.respect_robots and not feed_robots.can_fetch(norm_feed):
                continue
            if delay_seconds > 0:
                await asyncio.sleep(min(delay_seconds, 2.0))
            xml_text = await fetcher.fetch_feed_xml(norm_feed)
            frontier.delay_host(feed_host, delay_seconds)
            if not xml_text:
                continue
            parsed_feed = parse_feed_xml(xml_text, max_urls=enqueue_cap)
            for entry_url in parsed_feed.entry_urls:
                if frontier.seen_count >= enqueue_cap:
                    break
                try:
                    norm_entry = normalize_url(entry_url, base_url=norm_feed)
                    entry_host = extract_host(norm_entry)
                except ValueError:
                    continue
                if is_domain_permitted(entry_host, self.policy) and frontier.enqueue(
                    entry_url, norm_entry, depth=next_depth
                ):
                    discovered += 1
        return discovered

    def _get_job_control_flags(self, job_id: int) -> tuple[bool, bool]:
        with self.db.session() as session:
            job = CrawlJobRepository(session).get_job(job_id)
            if job is None:
                return True, False
            return bool(job.stop_requested), bool(job.paused)

    def _is_domain_blocked_in_db(self, host: str) -> bool:
        with self.db.session() as session:
            row = DomainRepository(session).get_by_host(host)
            return bool(row is not None and row.is_blocked)

    def _persist_job_progress(
        self,
        job_id: int,
        *,
        discovered: int,
        crawled: int,
        indexed: int,
        failed: int,
        status: str | None = None,
        error_summary: str | None = None,
        finished: bool = False,
    ) -> None:
        with self.db.session() as session:
            job = CrawlJobRepository(session).get_job(job_id)
            if job is None:
                return
            job.pages_discovered = discovered
            job.pages_crawled = crawled
            job.pages_indexed = indexed
            job.pages_failed = failed
            job.heartbeat_at = datetime.now(UTC)
            if status is not None:
                if status in {"stopped", "cancelled"} or job.stop_requested:
                    job.status = "cancelled" if status == "cancelled" else "stopped"
                elif status == "paused" or job.paused:
                    job.status = "paused"
                else:
                    job.status = status
            if error_summary is not None:
                job.error_summary = error_summary
            if finished:
                job.finished_at = datetime.now(UTC)

    async def run_job(self, job_id: int, on_page_fetched: PageIngestCallback) -> None:
        """Execute a persisted crawl job concurrently until frontier exhaustion, limit, or stop."""
        with self.db.session() as session:
            repo = CrawlJobRepository(session)
            job = repo.get_job(job_id)
            if job is None:
                raise ValueError(f"CrawlJob {job_id} does not exist")
            if job.stop_requested:
                job.status = "stopped"
                job.finished_at = datetime.now(UTC)
                return
            if job.paused:
                job.status = "paused"
                return
            seed_urls: list[str] = json.loads(job.seed_urls_json)
            job.status = "running"
            now = datetime.now(UTC)
            job.started_at = job.started_at or now
            job.heartbeat_at = now

        # Fresh per-job in-memory robots cache so stale transient states do not linger across jobs
        self._robots_cache.clear()
        frontier = UrlFrontier(
            max_depth=self.policy.max_depth,
            max_per_domain_concurrency=self.policy.max_per_domain_concurrency,
        )
        discovered_count = 0
        crawled_count = 0
        indexed_count = 0
        failed_count = 0
        stopped = False
        paused = False
        sitemaps_checked: set[RobotsCacheKey] = set()
        feeds_checked: set[str] = set()
        link_enqueue_cap = max(self.policy.max_pages * 10, 200)

        for raw_seed in seed_urls:
            try:
                norm_seed = normalize_url(raw_seed)
                validate_url_target(
                    norm_seed,
                    allow_loopback=self.policy.allow_loopback_in_tests,
                    resolver=self.resolver,
                )
                host = extract_host(norm_seed)
                if not is_domain_permitted(host, self.policy):
                    raise UnsafeTargetError(f"Seed host '{host}' blocked by domain policy")
                if frontier.enqueue(raw_seed, norm_seed, depth=0):
                    discovered_count += 1
            except (ValueError, UnsafeTargetError) as exc:
                failed_count += 1
                with self.db.session() as session:
                    CrawlJobRepository(session).add_attempt(
                        CrawlAttempt(
                            crawl_job_id=job_id,
                            url=raw_seed,
                            normalized_url=raw_seed,
                            depth=0,
                            status="blocked_policy",
                            error_message=str(exc),
                        )
                    )

        async def _process_item(
            fetcher: SafeHttpFetcher, item_url: str, item_norm: str, item_host: str, item_depth: int
        ) -> None:
            nonlocal discovered_count, crawled_count, indexed_count, failed_count
            parts = urlsplit(item_norm)
            scheme = parts.scheme
            port = parts.port
            origin_key: RobotsCacheKey = (scheme, item_host, _normalize_port(scheme, port))
            domain_delay = self.policy.default_delay_seconds
            domain_id: int | None = None
            attempt_id: int | None = None

            try:
                if not is_domain_permitted(item_host, self.policy) or self._is_domain_blocked_in_db(
                    item_host
                ):
                    with self.db.session() as session:
                        CrawlJobRepository(session).add_attempt(
                            CrawlAttempt(
                                crawl_job_id=job_id,
                                url=item_url,
                                normalized_url=item_norm,
                                depth=item_depth,
                                status="blocked_policy",
                                error_message=f"Domain '{item_host}' excluded by crawl policy",
                            )
                        )
                    return

                robots_policy, domain_id = await self._get_robots_policy(
                    fetcher, scheme, item_host, port
                )
                if robots_policy.crawl_delay is not None:
                    domain_delay = max(domain_delay, robots_policy.crawl_delay)

                if self.policy.respect_robots and not robots_policy.can_fetch(item_norm):
                    with self.db.session() as session:
                        CrawlJobRepository(session).add_attempt(
                            CrawlAttempt(
                                crawl_job_id=job_id,
                                domain_id=domain_id,
                                url=item_url,
                                normalized_url=item_norm,
                                depth=item_depth,
                                status="skipped_robots",
                                error_message="Disallowed by robots.txt",
                            )
                        )
                    return

                if origin_key not in sitemaps_checked and self.policy.max_depth >= 1:
                    sitemaps_checked.add(origin_key)
                    candidate_sitemaps = list(robots_policy.sitemaps)
                    if not candidate_sitemaps:
                        default_port = _normalize_port(scheme, port)
                        formatted_host = (
                            f"[{item_host}]"
                            if ":" in item_host and not item_host.startswith("[")
                            else item_host
                        )
                        is_default = (scheme == "http" and default_port == 80) or (
                            scheme == "https" and default_port == 443
                        )
                        netloc = (
                            formatted_host if is_default else f"{formatted_host}:{default_port}"
                        )
                        candidate_sitemaps = [f"{scheme}://{netloc}/sitemap.xml"]
                    discovered_count += await self._discover_from_sitemaps(
                        fetcher=fetcher,
                        frontier=frontier,
                        sitemap_urls=candidate_sitemaps,
                        origin_host=item_host,
                        origin_robots=robots_policy,
                        delay_seconds=domain_delay,
                    )

                existing_etag: str | None = None
                existing_last_mod: str | None = None
                existing_links: list[str] = []
                with self.db.session() as session:
                    existing_doc = DocumentRepository(session).get_by_normalized_url(item_norm)
                    if existing_doc is not None:
                        existing_etag = existing_doc.etag
                        existing_last_mod = existing_doc.last_modified
                        try:
                            parsed_links = json.loads(existing_doc.outgoing_links_json or "[]")
                            if isinstance(parsed_links, list):
                                existing_links = [
                                    str(link) for link in parsed_links if isinstance(link, str)
                                ]
                        except (TypeError, json.JSONDecodeError):
                            existing_links = []

                result = await fetcher.fetch_html(
                    item_norm,
                    if_none_match=existing_etag,
                    if_modified_since=existing_last_mod,
                )
                crawled_count += 1

                if result.not_modified:
                    with self.db.session() as session:
                        doc_row = DocumentRepository(session).get_by_normalized_url(item_norm)
                        if doc_row is not None:
                            doc_row.crawled_at = datetime.now(UTC)
                            if result.etag:
                                doc_row.etag = result.etag
                            if result.last_modified:
                                doc_row.last_modified = result.last_modified
                        CrawlJobRepository(session).add_attempt(
                            CrawlAttempt(
                                crawl_job_id=job_id,
                                domain_id=domain_id,
                                url=item_url,
                                normalized_url=result.normalized_final_url,
                                depth=item_depth,
                                status="not_modified",
                                http_status=304,
                                duration_ms=result.duration_ms,
                            )
                        )
                    if item_depth < self.policy.max_depth:
                        for link in existing_links:
                            if frontier.seen_count >= link_enqueue_cap:
                                break
                            try:
                                norm_link = normalize_url(link, base_url=result.final_url)
                                link_host = extract_host(norm_link)
                                if is_domain_permitted(link_host, self.policy) and frontier.enqueue(
                                    link, norm_link, depth=item_depth + 1
                                ):
                                    discovered_count += 1
                            except ValueError:
                                continue
                    return
                final_parts = urlsplit(result.normalized_final_url)
                final_host = extract_host(result.normalized_final_url)
                final_domain_id = domain_id
                redirect_already_seen = (
                    result.normalized_final_url != item_norm
                    and frontier.is_seen(result.normalized_final_url)
                )
                frontier.mark_seen(result.normalized_final_url)

                if result.normalized_final_url != item_norm:
                    if final_host != item_host:
                        frontier.delay_host(final_host, domain_delay)
                        final_robots, final_domain_id = await self._get_robots_policy(
                            fetcher, final_parts.scheme, final_host, final_parts.port
                        )
                        if final_robots.crawl_delay is not None:
                            frontier.delay_host(
                                final_host, max(domain_delay, final_robots.crawl_delay)
                            )
                    else:
                        final_robots = robots_policy
                    if self.policy.respect_robots and not final_robots.can_fetch(
                        result.normalized_final_url
                    ):
                        with self.db.session() as session:
                            CrawlJobRepository(session).add_attempt(
                                CrawlAttempt(
                                    crawl_job_id=job_id,
                                    domain_id=final_domain_id,
                                    url=item_url,
                                    normalized_url=result.normalized_final_url,
                                    depth=item_depth,
                                    status="skipped_robots",
                                    http_status=result.status_code,
                                    redirect_url=result.redirect_chain[-1]
                                    if result.redirect_chain
                                    else None,
                                    error_message="Redirect target disallowed by robots.txt",
                                )
                            )
                        return

                with self.db.session() as session:
                    attempt = CrawlJobRepository(session).add_attempt(
                        CrawlAttempt(
                            crawl_job_id=job_id,
                            domain_id=final_domain_id,
                            url=item_url,
                            normalized_url=result.normalized_final_url,
                            depth=item_depth,
                            status="fetched",
                            http_status=result.status_code,
                            content_type=result.content_type,
                            content_length=result.content_length,
                            redirect_url=result.redirect_chain[-1]
                            if result.redirect_chain
                            else None,
                            duration_ms=result.duration_ms,
                        )
                    )
                    attempt_id = attempt.id

                if redirect_already_seen:
                    return

                meta_noindex, meta_nofollow = extract_meta_robots_directives(
                    result.html, self.user_agent
                )
                page_noindex = result.x_robots_noindex or meta_noindex
                page_nofollow = result.x_robots_nofollow or meta_nofollow
                if self.policy.respect_robots and page_noindex:
                    with self.db.session() as session:
                        existing_attempt = session.get(CrawlAttempt, attempt_id)
                        if existing_attempt is not None:
                            existing_attempt.status = "skipped_noindex"
                            existing_attempt.error_message = (
                                "Skipped due to X-Robots-Tag or meta robots noindex directive"
                            )
                    if item_depth < self.policy.max_depth and not page_nofollow:
                        from app.parser.html_parser import parse_html_document

                        parsed_links = await asyncio.to_thread(
                            lambda: list(
                                parse_html_document(result.html, base_url=result.final_url).links
                            )
                        )
                        for link in parsed_links:
                            if frontier.seen_count >= link_enqueue_cap:
                                break
                            try:
                                norm_link = normalize_url(link, base_url=result.final_url)
                                link_host = extract_host(norm_link)
                                if is_domain_permitted(link_host, self.policy) and frontier.enqueue(
                                    link, norm_link, depth=item_depth + 1
                                ):
                                    discovered_count += 1
                            except ValueError:
                                continue
                    return

                if (
                    self.js_renderer is not None
                    and not (self.policy.respect_robots and page_noindex)
                    and looks_like_js_shell(result.html)
                ):
                    try:
                        rendered = await self.js_renderer.render_html(result.final_url)
                        if rendered.strip():
                            result = FetchResult(
                                requested_url=result.requested_url,
                                final_url=result.final_url,
                                normalized_final_url=result.normalized_final_url,
                                status_code=result.status_code,
                                content_type=result.content_type,
                                content_length=len(rendered.encode("utf-8")),
                                html=rendered,
                                redirect_chain=result.redirect_chain,
                                duration_ms=result.duration_ms,
                                etag=result.etag,
                                last_modified=result.last_modified,
                                not_modified=result.not_modified,
                                x_robots_noindex=result.x_robots_noindex,
                                x_robots_nofollow=result.x_robots_nofollow,
                            )
                    except JsRendererError as exc:
                        logger.warning(
                            "Optional JS render fallback to static HTML for %s: %s",
                            result.final_url,
                            exc,
                        )
                    else:
                        # Re-check meta robots directives after client-side rendering
                        rendered_noindex, rendered_nofollow = extract_meta_robots_directives(
                            result.html, self.user_agent
                        )
                        page_noindex = page_noindex or rendered_noindex
                        page_nofollow = page_nofollow or rendered_nofollow
                        if self.policy.respect_robots and page_noindex:
                            with self.db.session() as session:
                                existing_attempt = session.get(CrawlAttempt, attempt_id)
                                if existing_attempt is not None:
                                    existing_attempt.status = "skipped_noindex"
                                    existing_attempt.error_message = (
                                        "Skipped due to meta robots noindex after JS rendering"
                                    )
                            return

                discovered_links = await on_page_fetched(result, final_domain_id)
                indexed_count += 1

                if item_depth < self.policy.max_depth and not (
                    self.policy.respect_robots and page_nofollow
                ):
                    feed_candidates = [
                        furl
                        for furl in discover_feed_urls(result.html, base_url=result.final_url)
                        if furl not in feeds_checked
                    ]
                    if feed_candidates:
                        for furl in feed_candidates[:3]:
                            feeds_checked.add(furl)
                        discovered_count += await self._discover_from_feeds(
                            fetcher=fetcher,
                            frontier=frontier,
                            feed_urls=feed_candidates,
                            origin_host=final_host,
                            origin_robots=final_robots
                            if result.normalized_final_url != item_norm
                            else robots_policy,
                            delay_seconds=domain_delay,
                            enqueue_cap=link_enqueue_cap,
                            next_depth=item_depth + 1,
                        )
                    for link in discovered_links:
                        if frontier.seen_count >= link_enqueue_cap:
                            break
                        try:
                            norm_link = normalize_url(link, base_url=result.final_url)
                            link_host = extract_host(norm_link)
                            if is_domain_permitted(link_host, self.policy) and frontier.enqueue(
                                link, norm_link, depth=item_depth + 1
                            ):
                                discovered_count += 1
                        except ValueError:
                            continue

            except asyncio.CancelledError:
                raise
            except FetchError as exc:
                failed_count += 1
                with self.db.session() as session:
                    CrawlJobRepository(session).add_attempt(
                        CrawlAttempt(
                            crawl_job_id=job_id,
                            domain_id=domain_id,
                            url=item_url,
                            normalized_url=item_norm,
                            depth=item_depth,
                            status="blocked_policy"
                            if exc.error_code in {"unsafe_target", "blocked_policy"}
                            else "failed",
                            http_status=exc.http_status,
                            redirect_url=exc.redirect_url,
                            error_message=str(exc),
                        )
                    )
            except Exception as exc:
                failed_count += 1
                logger.warning("Unexpected error crawling %s: %s", item_norm, exc)
                with self.db.session() as session:
                    if attempt_id is not None:
                        existing = session.get(CrawlAttempt, attempt_id)
                        if existing is not None:
                            existing.status = "failed"
                            existing.error_message = str(exc)
                    else:
                        CrawlJobRepository(session).add_attempt(
                            CrawlAttempt(
                                crawl_job_id=job_id,
                                domain_id=domain_id,
                                url=item_url,
                                normalized_url=item_norm,
                                depth=item_depth,
                                status="failed",
                                error_message=str(exc),
                            )
                        )
            finally:
                frontier.release_host(item_host, delay_seconds=domain_delay)

        try:
            async with SafeHttpFetcher(
                user_agent=self.user_agent,
                policy=self.policy,
                resolver=self.resolver,
                transport=self.transport,
            ) as fetcher:
                active_tasks: set[asyncio.Task[None]] = set()
                try:
                    while (
                        not stopped
                        and not paused
                        and (
                            (crawled_count < self.policy.max_pages and len(frontier) > 0)
                            or bool(active_tasks)
                        )
                    ):
                        stop_req, pause_req = self._get_job_control_flags(job_id)
                        if stop_req:
                            stopped = True
                            break
                        if pause_req:
                            paused = True
                            break

                        wait_seconds = 0.0
                        while (
                            len(active_tasks) < self.policy.max_concurrency
                            and crawled_count + len(active_tasks) < self.policy.max_pages
                            and len(frontier) > 0
                        ):
                            item, wait_seconds = frontier.pop_ready()
                            if item is None:
                                break
                            task = asyncio.create_task(
                                _process_item(
                                    fetcher,
                                    item.url,
                                    item.normalized_url,
                                    item.host,
                                    item.depth,
                                )
                            )
                            active_tasks.add(task)

                        if active_tasks:
                            done, pending = await asyncio.wait(
                                active_tasks,
                                timeout=0.2,
                                return_when=asyncio.FIRST_COMPLETED,
                            )
                            active_tasks = set(pending)
                            for finished_task in done:
                                if not finished_task.cancelled():
                                    finished_task.result()
                            self._persist_job_progress(
                                job_id,
                                discovered=discovered_count,
                                crawled=crawled_count,
                                indexed=indexed_count,
                                failed=failed_count,
                            )
                        elif len(frontier) > 0:
                            await asyncio.sleep(min(max(wait_seconds, 0.02), 0.2))
                finally:
                    if active_tasks:
                        for task in active_tasks:
                            task.cancel()
                        await asyncio.gather(*active_tasks, return_exceptions=True)

            final_status = (
                "stopped"
                if stopped
                else (
                    "paused"
                    if paused
                    else (
                        "failed"
                        if failed_count > 0 and indexed_count == 0
                        else (
                            "completed_with_errors"
                            if failed_count > 0 and indexed_count > 0
                            else "completed"
                        )
                    )
                )
            )
            self._persist_job_progress(
                job_id,
                discovered=discovered_count,
                crawled=crawled_count,
                indexed=indexed_count,
                failed=failed_count,
                status=final_status,
                finished=not paused,
            )
        except asyncio.CancelledError:
            self._persist_job_progress(
                job_id,
                discovered=discovered_count,
                crawled=crawled_count,
                indexed=indexed_count,
                failed=failed_count,
                status="cancelled",
                error_summary="Crawl task cancelled.",
                finished=True,
            )
            raise
        except Exception as exc:
            logger.exception("CrawlJob %s terminated with error: %s", job_id, exc)
            self._persist_job_progress(
                job_id,
                discovered=discovered_count,
                crawled=crawled_count,
                indexed=indexed_count,
                failed=failed_count,
                status="failed",
                error_summary=str(exc)[:500],
                finished=True,
            )
            raise
