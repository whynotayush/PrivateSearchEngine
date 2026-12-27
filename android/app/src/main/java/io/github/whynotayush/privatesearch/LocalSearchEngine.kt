package io.github.whynotayush.privatesearch

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.URI
import java.net.URL
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.Locale
import java.util.UUID
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicInteger
import java.util.regex.Pattern
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt

/**
 * Self-contained on-device SQLite (FTS5 with FTS4/LIKE fallback) search engine
 * so the Android APK works completely offline with zero remote server required.
 */
class LocalSearchEngine(context: Context) : SQLiteOpenHelper(context, DB_NAME, null, DB_VERSION) {

    private var ftsMode: String = "none"
    private val crawlJobs = CopyOnWriteArrayList<JSONObject>()
    private val nextJobId = AtomicInteger(1)

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT NOT NULL UNIQUE,
                domain TEXT NOT NULL,
                title TEXT NOT NULL,
                meta_description TEXT NOT NULL DEFAULT '',
                main_text TEXT NOT NULL,
                language TEXT DEFAULT 'en',
                doc_type TEXT NOT NULL DEFAULT 'web',
                file_type TEXT,
                programming_lang TEXT,
                code_symbols TEXT NOT NULL DEFAULT '[]',
                word_count INTEGER NOT NULL DEFAULT 0,
                crawled_at TEXT NOT NULL
            )
            """.trimIndent(),
        )
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS bookmarks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER,
                url TEXT NOT NULL,
                title TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """.trimIndent(),
        )
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """.trimIndent(),
        )
        initFts(db)
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        onCreate(db)
    }

    override fun onOpen(db: SQLiteDatabase) {
        super.onOpen(db)
        if (ftsMode == "none") {
            initFts(db)
        }
    }

    private fun initFts(db: SQLiteDatabase) {
        try {
            db.execSQL(
                "CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(" +
                    "title, main_text, domain, content='documents', content_rowid='id')",
            )
            ftsMode = "fts5"
        } catch (_: Exception) {
            try {
                db.execSQL(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts4 USING fts4(" +
                        "title, main_text, domain, content='documents')",
                )
                ftsMode = "fts4"
            } catch (_: Exception) {
                ftsMode = "like"
            }
        }
    }

    private fun syncFtsInsert(db: SQLiteDatabase, id: Long, title: String, body: String, domain: String) {
        try {
            when (ftsMode) {
                "fts5" -> db.execSQL(
                    "INSERT INTO documents_fts(rowid, title, main_text, domain) VALUES(?, ?, ?, ?)",
                    arrayOf<Any>(id, title, body, domain),
                )
                "fts4" -> db.execSQL(
                    "INSERT INTO documents_fts4(docid, title, main_text, domain) VALUES(?, ?, ?, ?)",
                    arrayOf<Any>(id, title, body, domain),
                )
            }
        } catch (_: Exception) {
            // Keep documents table authoritative even if OEM SQLite rejects FTS write
        }
    }

    private fun syncFtsDelete(db: SQLiteDatabase, id: Long, title: String, body: String, domain: String) {
        try {
            when (ftsMode) {
                "fts5" -> db.execSQL(
                    "INSERT INTO documents_fts(documents_fts, rowid, title, main_text, domain) VALUES('delete', ?, ?, ?, ?)",
                    arrayOf<Any>(id, title, body, domain),
                )
                "fts4" -> db.execSQL(
                    "DELETE FROM documents_fts4 WHERE docid = ?",
                    arrayOf<Any>(id),
                )
            }
        } catch (_: Exception) {
            // ignore
        }
    }

    @Synchronized
    fun indexedDocumentCount(): Int {
        readableDatabase.rawQuery("SELECT COUNT(*) FROM documents", null).use { c ->
            return if (c.moveToFirst()) c.getInt(0) else 0
        }
    }

    fun healthJson(): JSONObject {
        val count = indexedDocumentCount()
        return JSONObject()
            .put("status", "ok")
            .put("app_name", "Private Search Engine")
            .put("version", APP_VERSION)
            .put("deployment_mode", "android_standalone")
            .put("queue_backend", "on_device")
            .put("database_dialect", "sqlite_$ftsMode")
            .put("database_ok", true)
            .put("indexed_documents", count)
            .put("embeddings_enabled", false)
            .put("embeddings_available", false)
            .put("embedding_model", JSONObject.NULL)
            .put("scheduler_enabled", false)
            .put("federation_enabled", false)
            .put("otel_enabled", false)
            .put("peer_count", 0)
    }

    fun settingsJson(): JSONObject {
        val stored = mutableMapOf<String, String>()
        readableDatabase.rawQuery("SELECT key, value FROM settings", null).use { c ->
            while (c.moveToNext()) {
                stored[c.getString(0)] = c.getString(1)
            }
        }
        return JSONObject()
            .put("default_search_mode", stored["default_search_mode"] ?: "keyword")
            .put("default_page_size", stored["default_page_size"]?.toIntOrNull() ?: 10)
            .put("max_page_size", stored["max_page_size"]?.toIntOrNull() ?: 50)
            .put("bm25_k1", stored["bm25_k1"]?.toDoubleOrNull() ?: 1.2)
            .put("bm25_b", stored["bm25_b"]?.toDoubleOrNull() ?: 0.75)
            .put("rrf_k", stored["rrf_k"]?.toIntOrNull() ?: 60)
            .put("keyword_weight", stored["keyword_weight"]?.toDoubleOrNull() ?: 0.65)
            .put("semantic_weight", stored["semantic_weight"]?.toDoubleOrNull() ?: 0.35)
            .put("freshness_weight", stored["freshness_weight"]?.toDoubleOrNull() ?: 0.1)
            .put("pagerank_weight", 0.15)
            .put("anchor_weight", 0.25)
            .put("reranker_mode", "none")
            .put("reranker_top_k", 20)
            .put("safe_search_mode", stored["safe_search_mode"] ?: "moderate")
            .put("history_retention_days", stored["history_retention_days"]?.toIntOrNull() ?: 30)
            .put("store_search_history", false)
            .put("offline_cache_enabled", false)
            .put("federation_enabled", false)
            .put("clustering_enabled", stored["clustering_enabled"]?.toBooleanStrictOrNull() ?: true)
            .put("prf_enabled", false)
            .put("allow_external_image_previews", false)
            .put("otel_enabled", false)
            .put("backup_backend", "on_device")
            .put("embeddings_enabled", false)
            .put("embeddings_available", false)
            .put("embedding_model_name", "BAAI/bge-small-en-v1.5")
    }

    @Synchronized
    fun updateSettings(patch: JSONObject): JSONObject {
        val db = writableDatabase
        val keys = listOf(
            "default_search_mode",
            "default_page_size",
            "max_page_size",
            "bm25_k1",
            "bm25_b",
            "rrf_k",
            "safe_search_mode",
            "clustering_enabled",
        )
        for (k in keys) {
            if (patch.has(k) && !patch.isNull(k)) {
                val cv = ContentValues().apply {
                    put("key", k)
                    put("value", patch.get(k).toString())
                }
                db.insertWithOnConflict("settings", null, cv, SQLiteDatabase.CONFLICT_REPLACE)
            }
        }
        return settingsJson()
    }

    private fun ftsIndexedCount(): Int {
        if (ftsMode != "fts5") return 0
        return try {
            readableDatabase.rawQuery("SELECT COUNT(*) FROM documents_fts", null).use { c ->
                if (c.moveToFirst()) c.getInt(0) else 0
            }
        } catch (_: Exception) {
            0
        }
    }

    @Synchronized
    fun statsJson(): JSONObject {
        var totalDocs = 0
        var totalTokens = 0
        val domains = mutableMapOf<String, Int>()
        val vocab = mutableSetOf<String>()
        readableDatabase.rawQuery("SELECT domain, word_count, title, main_text FROM documents", null).use { c ->
            while (c.moveToNext()) {
                totalDocs += 1
                val dom = c.getString(0)
                totalTokens += c.getInt(1)
                domains[dom] = (domains[dom] ?: 0) + 1
                tokenize(c.getString(2)).forEach { vocab.add(it) }
                tokenize(c.getString(3).take(4000)).forEach { vocab.add(it) }
            }
        }
        val avg = if (totalDocs > 0) totalTokens.toDouble() / totalDocs else 0.0
        val topArr = JSONArray()
        domains.entries.sortedByDescending { it.value }.take(10).forEach { (host, cnt) ->
            topArr.put(
                JSONObject()
                    .put("host", host)
                    .put("doc_count", cnt)
                    .put("crawl_delay_seconds", JSONObject.NULL)
                    .put("last_crawled_at", JSONObject.NULL),
            )
        }
        return JSONObject()
            .put("total_documents", totalDocs)
            .put("total_tokens", totalTokens)
            .put("avg_doc_length", avg)
            .put("vocabulary_size", vocab.size)
            .put("fts5_documents", ftsIndexedCount())
            .put("embeddings_enabled", false)
            .put("embeddings_available", false)
            .put("embedding_model_name", JSONObject.NULL)
            .put("top_domains", topArr)
    }

    @Synchronized
    fun upsertDocument(
        url: String,
        title: String,
        description: String,
        mainText: String,
        docType: String = "web",
        fileType: String? = null,
        programmingLang: String? = null,
        symbols: List<String> = emptyList(),
        language: String = "en",
    ): Long {
        val db = writableDatabase
        val domain = runCatching { URI(url).host?.lowercase(Locale.US).orEmpty() }
            .getOrDefault("local.invalid")
            .ifBlank { "local.invalid" }
        val cleanTitle = title.trim().ifBlank { url }
        val cleanText = mainText.trim()
        val wc = tokenize(cleanText).size
        val now = Instant.now().toString()

        db.rawQuery("SELECT id, title, main_text, domain FROM documents WHERE url = ?", arrayOf(url)).use { c ->
            if (c.moveToFirst()) {
                val existingId = c.getLong(0)
                syncFtsDelete(db, existingId, c.getString(1), c.getString(2), c.getString(3))
                val cv = ContentValues().apply {
                    put("domain", domain)
                    put("title", cleanTitle)
                    put("meta_description", description.trim().take(400))
                    put("main_text", cleanText)
                    put("language", language)
                    put("doc_type", docType)
                    put("file_type", fileType)
                    put("programming_lang", programmingLang)
                    put("code_symbols", JSONArray(symbols).toString())
                    put("word_count", wc)
                    put("crawled_at", now)
                }
                db.update("documents", cv, "id = ?", arrayOf(existingId.toString()))
                syncFtsInsert(db, existingId, cleanTitle, cleanText, domain)
                return existingId
            }
        }
        val cv = ContentValues().apply {
            put("url", url)
            put("domain", domain)
            put("title", cleanTitle)
            put("meta_description", description.trim().take(400))
            put("main_text", cleanText)
            put("language", language)
            put("doc_type", docType)
            put("file_type", fileType)
            put("programming_lang", programmingLang)
            put("code_symbols", JSONArray(symbols).toString())
            put("word_count", wc)
            put("crawled_at", now)
        }
        val rowId = db.insert("documents", null, cv)
        if (rowId > 0) {
            syncFtsInsert(db, rowId, cleanTitle, cleanText, domain)
        }
        return rowId
    }

    @Synchronized
    fun ingestStarterPack(): JSONObject {
        val docs = listOf(
            StarterDoc(
                "welcome-guide.md",
                "Welcome to Private Search Engine",
                "docs",
                "md",
                null,
                "Private Search Engine runs an independent, privacy-first search index directly on your device using SQLite FTS5. Zero external search APIs, zero telemetry, and instant answers for math, percentages, colors, timestamps, and CIDR subnets.",
            ),
            StarterDoc(
                "query-operators.md",
                "Query Operators Reference",
                "docs",
                "md",
                null,
                "Use exact quotes \"bm25 ranking\", site:local.invalid, -site:ads.example, intitle:privacy, -excluded, prog:python, lang:en, and bangs !code, !docs, !bm to filter results cleanly.",
            ),
            StarterDoc(
                "bm25f-ranking.md",
                "BM25F Ranking Signals",
                "docs",
                "md",
                null,
                "BM25F combines term frequency saturation (k1=1.2), length normalization (b=0.75), inverse document frequency, title weighting, and exact phrase matching to rank relevant documents transparently.",
            ),
            StarterDoc(
                "bm25_example.py",
                "BM25 Python Reference Implementation",
                "code",
                "py",
                "python",
                "import math\n\ndef compute_idf(df: int, n_docs: int) -> float:\n    return math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))\n\ndef compute_bm25(tf: int, idf: float, dl: int, avgdl: float, k1: float = 1.2, b: float = 0.75) -> float:\n    denom = tf + k1 * (1.0 - b + b * dl / max(avgdl, 1.0))\n    return idf * (tf * (k1 + 1.0)) / max(denom, 1e-9)\n",
            ),
            StarterDoc(
                "privacy-security.md",
                "Privacy and Security Architecture",
                "docs",
                "md",
                null,
                "All privacy-risky features default OFF: search history, offline caching, external image previews, federation, and telemetry. Private Mode uses POST requests and disables suggest prefix calls.",
            ),
            StarterDoc(
                "multilingual-guide.md",
                "Multilingual Retrieval Guide",
                "docs",
                "md",
                null,
                "Tokenization handles Latin accents, Unicode letters, and mixed scripts cleanly without transmitting queries to remote cloud providers. Filter by language with lang:en or the facet pills.",
            ),
        )
        val ids = JSONArray()
        for (doc in docs) {
            val symbols = if (doc.progLang != null) extractCodeSymbols(doc.content) else emptyList()
            val id = upsertDocument(
                url = "https://local.invalid/starter-pack/${doc.filename}",
                title = doc.title,
                description = doc.content.lineSequence().firstOrNull { it.isNotBlank() }.orEmpty().take(180),
                mainText = doc.content,
                docType = doc.docType,
                fileType = doc.fileType,
                programmingLang = doc.progLang,
                symbols = symbols,
                language = "en",
            )
            if (id > 0) ids.put(id)
        }
        return JSONObject()
            .put("indexed_count", ids.length())
            .put("document_ids", ids)
            .put("skipped", JSONArray())
    }

    @Synchronized
    fun ingestUploadedFile(filename: String, data: ByteArray): JSONObject {
        val safeName = filename.substringAfterLast('/').substringAfterLast('\\').ifBlank { "upload.txt" }
        val ext = safeName.substringAfterLast('.', "txt").lowercase(Locale.US)
        val textRaw = String(data, StandardCharsets.UTF_8)
        val isHtml = ext == "html" || ext == "htm"
        val cleanText = if (isHtml) stripHtml(textRaw) else textRaw
        val title = if (isHtml) extractHtmlTitle(textRaw).ifBlank { safeName } else {
            textRaw.lineSequence().firstOrNull { it.startsWith("# ") }?.removePrefix("# ")?.trim()
                ?.ifBlank { safeName } ?: safeName
        }
        val progLang = when (ext) {
            "py" -> "python"
            "js", "mjs" -> "javascript"
            "ts", "tsx" -> "typescript"
            "kt" -> "kotlin"
            "rs" -> "rust"
            "go" -> "go"
            else -> null
        }
        val docType = when {
            progLang != null -> "code"
            ext in setOf("md", "rst") -> "docs"
            else -> "documents"
        }
        val symbols = if (progLang != null) extractCodeSymbols(textRaw) else emptyList()
        val id = upsertDocument(
            url = "https://local.invalid/uploads/${safeName.replace(" ", "-")}",
            title = title,
            description = cleanText.lineSequence().firstOrNull { it.isNotBlank() }.orEmpty().take(180),
            mainText = cleanText,
            docType = docType,
            fileType = ext,
            programmingLang = progLang,
            symbols = symbols,
            language = "en",
        )
        return JSONObject()
            .put("indexed_count", if (id > 0) 1 else 0)
            .put("document_ids", JSONArray().apply { if (id > 0) put(id) })
            .put("skipped", JSONArray())
    }

    fun startCrawlJob(payload: JSONObject): JSONObject {
        val seedsArr = payload.optJSONArray("seed_urls") ?: JSONArray()
        val seeds = mutableListOf<String>()
        for (i in 0 until seedsArr.length()) {
            val s = seedsArr.optString(i).trim()
            if (s.isNotEmpty()) seeds.add(s)
        }
        val jobId = nextJobId.getAndIncrement()
        val now = Instant.now().toString()
        val job = JSONObject()
            .put("id", jobId)
            .put("seed_urls", JSONArray(seeds))
            .put("status", "running")
            .put("max_depth", 0)
            .put("max_pages", seeds.size.coerceAtLeast(1))
            .put("allowed_domains", JSONArray())
            .put("blocked_domains", JSONArray())
            .put("pages_discovered", seeds.size)
            .put("pages_crawled", 0)
            .put("pages_indexed", 0)
            .put("pages_failed", 0)
            .put("error_summary", JSONObject.NULL)
            .put("stop_requested", false)
            .put("started_at", now)
            .put("finished_at", JSONObject.NULL)
            .put("created_at", now)
            .put("attempts", JSONArray())
        crawlJobs.add(0, job)
        Thread {
            var crawled = 0
            var indexed = 0
            var failed = 0
            val attempts = JSONArray()
            for (seed in seeds.take(10)) {
                val t0 = System.currentTimeMillis()
                try {
                    val result = fetchAndIndexPublicUrl(seed)
                    crawled += 1
                    indexed += 1
                    attempts.put(
                        JSONObject()
                            .put("id", attempts.length() + 1)
                            .put("url", seed)
                            .put("normalized_url", seed)
                            .put("depth", 0)
                            .put("status", "indexed")
                            .put("http_status", result.first)
                            .put("content_type", "text/html")
                            .put("content_length", result.second)
                            .put("redirect_url", JSONObject.NULL)
                            .put("error_message", JSONObject.NULL)
                            .put("duration_ms", System.currentTimeMillis() - t0)
                            .put("attempted_at", Instant.now().toString()),
                    )
                } catch (ex: Exception) {
                    crawled += 1
                    failed += 1
                    attempts.put(
                        JSONObject()
                            .put("id", attempts.length() + 1)
                            .put("url", seed)
                            .put("normalized_url", seed)
                            .put("depth", 0)
                            .put("status", "failed")
                            .put("http_status", JSONObject.NULL)
                            .put("content_type", JSONObject.NULL)
                            .put("content_length", JSONObject.NULL)
                            .put("redirect_url", JSONObject.NULL)
                            .put("error_message", ex.message ?: "Crawl failed")
                            .put("duration_ms", System.currentTimeMillis() - t0)
                            .put("attempted_at", Instant.now().toString()),
                    )
                }
            }
            synchronized(job) {
                job.put("pages_crawled", crawled)
                job.put("pages_indexed", indexed)
                job.put("pages_failed", failed)
                job.put("attempts", attempts)
                job.put("status", if (failed > 0 && indexed == 0) "failed" else "completed")
                job.put("finished_at", Instant.now().toString())
            }
        }.start()
        return job
    }

    fun listCrawlJobs(): JSONArray {
        val arr = JSONArray()
        for (j in crawlJobs) {
            synchronized(j) {
                arr.put(JSONObject(j.toString()))
            }
        }
        return arr
    }

    private fun validatePublicHost(rawUrl: String): URI {
        val uri = URI(rawUrl)
        val scheme = uri.scheme?.lowercase(Locale.US) ?: throw IllegalArgumentException("Missing scheme")
        if (scheme != "http" && scheme != "https") {
            throw IllegalArgumentException("Only http/https URLs allowed")
        }
        if (!uri.userInfo.isNullOrBlank()) {
            throw SecurityException("Embedded URL credentials are not allowed")
        }
        val host = uri.host ?: throw IllegalArgumentException("Missing host")
        val addrs = InetAddress.getAllByName(host)
        for (addr in addrs) {
            if (addr.isLoopbackAddress || addr.isSiteLocalAddress || addr.isLinkLocalAddress || addr.isAnyLocalAddress || addr.isMulticastAddress) {
                throw SecurityException("Blocked private or loopback target: $host")
            }
        }
        return uri
    }

    private fun isAllowedByRobots(targetUri: URI): Boolean {
        val portPart = if (targetUri.port != -1) ":${targetUri.port}" else ""
        val robotsUrl = "${targetUri.scheme}://${targetUri.host}$portPart/robots.txt"
        return try {
            val conn = (URL(robotsUrl).openConnection() as HttpURLConnection).apply {
                connectTimeout = 3000
                readTimeout = 3000
                instanceFollowRedirects = false
                setRequestProperty("User-Agent", "PrivateSearchAndroid/$APP_VERSION")
            }
            val code = conn.responseCode
            if (code == 404 || code == 410) {
                conn.disconnect()
                return true
            }
            if (code == 401 || code == 403) {
                conn.disconnect()
                return false
            }
            if (code !in 200..299) {
                conn.disconnect()
                return true
            }
            val buf = ByteArrayOutputStream()
            BufferedInputStream(conn.inputStream).use { stream ->
                val chunk = ByteArray(2048)
                while (buf.size() < 65_536) {
                    val n = stream.read(chunk)
                    if (n <= 0) break
                    buf.write(chunk, 0, min(n, 65_536 - buf.size()))
                }
            }
            conn.disconnect()
            val text = buf.toString(StandardCharsets.UTF_8.name())
            val reqPath = targetUri.rawPath.orEmpty().ifEmpty { "/" }
            var inRelevantAgent = false
            var longestAllow = -1
            var longestDisallow = -1
            for (rawLine in text.lineSequence()) {
                val line = rawLine.substringBefore('#').trim()
                if (line.isEmpty()) continue
                val colon = line.indexOf(':')
                if (colon <= 0) continue
                val key = line.substring(0, colon).trim().lowercase(Locale.US)
                val value = line.substring(colon + 1).trim()
                when (key) {
                    "user-agent" -> {
                        val ua = value.lowercase(Locale.US)
                        inRelevantAgent = ua == "*" || ua.contains("privatesearch")
                    }
                    "allow" -> if (inRelevantAgent && value.isNotEmpty() && reqPath.startsWith(value)) {
                        longestAllow = max(longestAllow, value.length)
                    }
                    "disallow" -> if (inRelevantAgent && value.isNotEmpty() && reqPath.startsWith(value)) {
                        longestDisallow = max(longestDisallow, value.length)
                    }
                }
            }
            longestDisallow < 0 || longestAllow >= longestDisallow
        } catch (_: Exception) {
            true
        }
    }

    private fun fetchAndIndexPublicUrl(rawUrl: String): Pair<Int, Int> {
        var currentUrl = rawUrl
        var hops = 0
        var conn: HttpURLConnection
        var status: Int
        while (true) {
            val uri = validatePublicHost(currentUrl)
            if (!isAllowedByRobots(uri)) {
                throw SecurityException("Blocked by robots.txt policy: $currentUrl")
            }
            conn = (URL(currentUrl).openConnection() as HttpURLConnection).apply {
                connectTimeout = 6000
                readTimeout = 8000
                instanceFollowRedirects = false
                setRequestProperty("User-Agent", "PrivateSearchAndroid/$APP_VERSION")
            }
            status = conn.responseCode
            if (status in setOf(301, 302, 303, 307, 308)) {
                val location = conn.getHeaderField("Location").orEmpty().trim()
                conn.disconnect()
                if (location.isEmpty() || hops >= 3) {
                    throw IllegalStateException("Redirect limit or missing Location header (HTTP $status)")
                }
                currentUrl = uri.resolve(location).toString()
                hops += 1
                continue
            }
            break
        }
        if (status !in 200..299) {
            conn.disconnect()
            throw IllegalStateException("HTTP $status")
        }
        val maxBytes = 1024 * 1024
        val buf = ByteArrayOutputStream()
        BufferedInputStream(conn.inputStream).use { stream ->
            val chunk = ByteArray(4096)
            while (buf.size() < maxBytes) {
                val n = stream.read(chunk)
                if (n <= 0) break
                buf.write(chunk, 0, min(n, maxBytes - buf.size()))
            }
        }
        conn.disconnect()
        val raw = buf.toString(StandardCharsets.UTF_8.name())
        val ct = conn.contentType.orEmpty().lowercase(Locale.US)
        val isHtml = ct.contains("html") || raw.contains("<html", ignoreCase = true)
        val title = if (isHtml) extractHtmlTitle(raw).ifBlank { currentUrl } else currentUrl
        val body = if (isHtml) stripHtml(raw) else raw
        val desc = if (isHtml) extractMetaDescription(raw).ifBlank { body.take(180) } else body.take(180)
        upsertDocument(
            url = currentUrl,
            title = title,
            description = desc,
            mainText = body,
            docType = "web",
            fileType = if (isHtml) "html" else "txt",
        )
        return Pair(status, buf.size())
    }

    @Synchronized
    fun search(
        rawQuery: String,
        vertical: String = "all",
        domainFilter: String = "",
        langFilter: String = "",
        sort: String = "relevance",
        page: Int = 1,
        pageSize: Int = 10,
        privateMode: Boolean = false,
        explain: Boolean = true,
    ): JSONObject {
        val startNs = System.nanoTime()
        val instantAnswer = tryInstantAnswer(rawQuery)
        val parsed = parseQuery(rawQuery)
        val effectiveVertical = parsed.verticalOverride ?: vertical.lowercase(Locale.US)
        val activeDomain = domainFilter.trim().lowercase(Locale.US).ifBlank { parsed.siteInclude }

        val terms = parsed.positiveTerms
        val candidateRows = loadCandidateRows(effectiveVertical, terms)
        val totalDocs = max(1, candidateRows.size)
        val avgDl = candidateRows.map { it.wordCount }.average().let { if (it.isNaN() || it <= 0.0) 1.0 else it }

        val dfMap = mutableMapOf<String, Int>()
        for (term in terms) {
            dfMap[term] = candidateRows.count { row ->
                row.lowerTitle.contains(term) || row.lowerText.contains(term)
            }
        }

        val scored = mutableListOf<ScoredDoc>()
        val domainCounts = mutableMapOf<String, Int>()
        val langCounts = mutableMapOf<String, Int>()

        for (row in candidateRows) {
            if (activeDomain.isNotBlank() && !row.domain.contains(activeDomain)) continue
            if (parsed.siteExclude.isNotBlank() && row.domain.contains(parsed.siteExclude)) continue
            if (langFilter.isNotBlank() && !row.language.equals(langFilter.trim(), ignoreCase = true)) continue
            if (parsed.langFilter.isNotBlank() && !row.language.equals(parsed.langFilter, ignoreCase = true)) continue
            if (parsed.progFilter.isNotBlank() && !row.programmingLang.orEmpty().equals(parsed.progFilter, ignoreCase = true)) continue
            if (parsed.inTitleTerms.any { !row.lowerTitle.contains(it) }) continue
            if (parsed.excludedTerms.any { row.lowerTitle.contains(it) || row.lowerText.contains(it) }) continue
            if (parsed.phrases.any { !row.lowerTitle.contains(it) && !row.lowerText.contains(it) }) continue

            var bm25 = 0.0
            var titleHits = 0
            val termBreakdown = JSONArray()

            for (term in terms) {
                val tfBody = countOccurrences(row.lowerText, term)
                val tfTitle = countOccurrences(row.lowerTitle, term)
                if (tfBody == 0 && tfTitle == 0) continue
                if (tfTitle > 0) titleHits += 1
                val df = dfMap[term] ?: 1
                val idf = kotlin.math.ln(1.0 + (totalDocs - df + 0.5) / (df + 0.5))
                val weightedTf = tfBody + tfTitle * 3.0
                val dl = max(1, row.wordCount).toDouble()
                val denom = weightedTf + 1.2 * (1.0 - 0.75 + 0.75 * dl / avgDl)
                val comp = idf * (weightedTf * 2.2) / max(denom, 1e-6)
                bm25 += comp
                termBreakdown.put(
                    JSONObject()
                        .put("term", term)
                        .put("term_frequency", tfBody)
                        .put("title_frequency", tfTitle)
                        .put("headings_frequency", 0)
                        .put("document_frequency", df)
                        .put("idf", idf)
                        .put("bm25_component", comp),
                )
            }

            val hasQueryFilters = terms.isNotEmpty() || parsed.phrases.isNotEmpty() || parsed.inTitleTerms.isNotEmpty()
            if (hasQueryFilters && terms.isNotEmpty() && bm25 <= 0.0) continue

            val phraseMatch = parsed.phrases.isNotEmpty() && parsed.phrases.all {
                row.lowerTitle.contains(it) || row.lowerText.contains(it)
            }
            val finalScore = bm25 + (if (phraseMatch) 1.5 else 0.0) + (if (terms.isEmpty()) 0.5 else 0.0)
            domainCounts[row.domain] = (domainCounts[row.domain] ?: 0) + 1
            langCounts[row.language] = (langCounts[row.language] ?: 0) + 1
            scored.add(
                ScoredDoc(
                    row = row,
                    score = finalScore,
                    bm25 = bm25,
                    titleRatio = if (terms.isEmpty()) 0.0 else titleHits.toDouble() / terms.size,
                    phraseMatch = phraseMatch,
                    termBreakdown = termBreakdown,
                ),
            )
        }

        if (sort == "date") {
            scored.sortByDescending { it.row.crawledAt }
        } else {
            scored.sortByDescending { it.score }
        }

        val safePage = max(1, page)
        val safeSize = pageSize.coerceIn(1, 50)
        val totalResults = scored.size
        val totalPages = if (totalResults == 0) 0 else ((totalResults + safeSize - 1) / safeSize)
        val offset = (safePage - 1) * safeSize
        val slice = if (offset >= totalResults) emptyList() else scored.subList(offset, min(totalResults, offset + safeSize))

        val resultsArr = JSONArray()
        for (sd in slice) {
            val r = sd.row
            val item = JSONObject()
                .put("document_id", r.id)
                .put("url", r.url)
                .put("normalized_url", r.url)
                .put("canonical_url", JSONObject.NULL)
                .put("domain", r.domain)
                .put("title", r.title)
                .put("title_segments", highlightSegments(r.title, terms))
                .put("snippet_segments", highlightSegments(buildSnippet(r.mainText, terms), terms))
                .put("meta_description", r.metaDescription)
                .put("language", r.language)
                .put("author", JSONObject.NULL)
                .put("doc_type", r.docType)
                .put("file_type", r.fileType ?: JSONObject.NULL)
                .put("programming_lang", r.programmingLang ?: JSONObject.NULL)
                .put("published_at", JSONObject.NULL)
                .put("crawled_at", r.crawledAt)
                .put("word_count", r.wordCount)
                .put("score", sd.score)

            if (r.docType == "code" || r.programmingLang != null) {
                item.put(
                    "code_meta",
                    JSONObject()
                        .put("programming_lang", r.programmingLang ?: "text")
                        .put("symbols", r.symbols)
                        .put("snippet", r.mainText.lineSequence().take(12).joinToString("\n"))
                        .put("line_count", r.mainText.lineSequence().count()),
                )
            }
            if (explain) {
                item.put(
                    "explanation",
                    JSONObject()
                        .put("mode", "keyword")
                        .put("final_score", sd.score)
                        .put("bm25_score", sd.bm25)
                        .put("bm25_k1", 1.2)
                        .put("bm25_b", 0.75)
                        .put("term_breakdown", sd.termBreakdown)
                        .put("semantic_similarity", JSONObject.NULL)
                        .put("rrf_keyword_rank", JSONObject.NULL)
                        .put("rrf_semantic_rank", JSONObject.NULL)
                        .put("rrf_score", JSONObject.NULL)
                        .put("title_match_ratio", sd.titleRatio)
                        .put("headings_match_ratio", 0.0)
                        .put("anchor_match_ratio", 0.0)
                        .put("exact_phrase_match", sd.phraseMatch)
                        .put("freshness_score", 0.5)
                        .put("pagerank_score", 0.0)
                        .put("domain_boost", 0.0)
                        .put("query_coverage_ratio", if (terms.isEmpty()) 1.0 else sd.termBreakdown.length().toDouble() / terms.size)
                        .put("signals_summary", JSONArray().put("On-device SQLite $ftsMode BM25F scoring")),
                )
            } else {
                item.put("explanation", JSONObject.NULL)
            }
            resultsArr.put(item)
        }

        val durMs = (System.nanoTime() - startNs) / 1_000_000.0
        val facets = JSONObject()
            .put(
                "domains",
                JSONArray().apply {
                    domainCounts.entries.sortedByDescending { it.value }.take(8).forEach { (k, v) ->
                        put(JSONObject().put("value", k).put("count", v))
                    }
                },
            )
            .put(
                "languages",
                JSONArray().apply {
                    langCounts.entries.sortedByDescending { it.value }.take(6).forEach { (k, v) ->
                        put(JSONObject().put("value", k).put("count", v))
                    }
                },
            )

        return JSONObject()
            .put("query", rawQuery)
            .put("normalized_query", rawQuery.trim().lowercase(Locale.US))
            .put("requested_mode", "keyword")
            .put("effective_mode", "keyword")
            .put("vertical", effectiveVertical)
            .put("private_mode", privateMode)
            .put("cached", false)
            .put("total_results", totalResults)
            .put("collapsed_count", 0)
            .put("page", safePage)
            .put("page_size", safeSize)
            .put("total_pages", totalPages)
            .put("duration_ms", durMs)
            .put("did_you_mean", JSONObject.NULL)
            .put("instant_answer", instantAnswer ?: JSONObject.NULL)
            .put("knowledge_card", JSONObject.NULL)
            .put("related_queries", JSONArray())
            .put("prf_terms", JSONArray())
            .put("clusters", JSONArray())
            .put("clustered_count", 0)
            .put("facets", facets)
            .put("results", resultsArr)
    }

    @Synchronized
    fun getDocumentDetail(id: Long): JSONObject? {
        readableDatabase.rawQuery(
            "SELECT id, url, domain, title, meta_description, main_text, language, doc_type, " +
                "file_type, programming_lang, code_symbols, word_count, crawled_at FROM documents WHERE id = ?",
            arrayOf(id.toString()),
        ).use { c ->
            if (!c.moveToFirst()) return null
            return JSONObject()
                .put("id", c.getLong(0))
                .put("url", c.getString(1))
                .put("normalized_url", c.getString(1))
                .put("canonical_url", JSONObject.NULL)
                .put("domain", c.getString(2))
                .put("title", c.getString(3))
                .put("meta_description", c.getString(4))
                .put("main_text", c.getString(5))
                .put("headings", JSONArray())
                .put("language", c.getString(6))
                .put("author", JSONObject.NULL)
                .put("doc_type", c.getString(7))
                .put("file_type", c.getString(8) ?: JSONObject.NULL)
                .put("programming_lang", c.getString(9) ?: JSONObject.NULL)
                .put("code_symbols", JSONArray(c.getString(10)))
                .put("http_status", 200)
                .put("word_count", c.getInt(11))
                .put("token_count", c.getInt(11))
                .put("is_duplicate_of_id", JSONObject.NULL)
                .put("is_cached_extract", true)
                .put("crawled_at", c.getString(12))
                .put("indexed_at", c.getString(12))
        }
    }

    @Synchronized
    fun deleteDocument(id: Long): Boolean {
        val db = writableDatabase
        db.rawQuery("SELECT title, main_text, domain FROM documents WHERE id = ?", arrayOf(id.toString())).use { c ->
            if (!c.moveToFirst()) return false
            syncFtsDelete(db, id, c.getString(0), c.getString(1), c.getString(2))
        }
        return db.delete("documents", "id = ?", arrayOf(id.toString())) > 0
    }

    @Synchronized
    fun listBookmarks(q: String = ""): JSONArray {
        val arr = JSONArray()
        val filter = q.trim().lowercase(Locale.US)
        readableDatabase.rawQuery(
            "SELECT id, document_id, url, title, notes, created_at FROM bookmarks ORDER BY id DESC",
            null,
        ).use { c ->
            while (c.moveToNext()) {
                val title = c.getString(3)
                val url = c.getString(2)
                if (filter.isNotEmpty() && !title.lowercase(Locale.US).contains(filter) && !url.lowercase(Locale.US).contains(filter)) {
                    continue
                }
                arr.put(
                    JSONObject()
                        .put("id", c.getLong(0))
                        .put("document_id", if (c.isNull(1)) JSONObject.NULL else c.getLong(1))
                        .put("url", url)
                        .put("title", title)
                        .put("notes", c.getString(4))
                        .put("collection_id", JSONObject.NULL)
                        .put("owner_id", "local")
                        .put("created_at", c.getString(5)),
                )
            }
        }
        return arr
    }

    @Synchronized
    fun createBookmark(payload: JSONObject): JSONObject {
        val url = payload.optString("url").trim()
        val title = payload.optString("title").trim().ifBlank { url }
        val notes = payload.optString("notes").trim()
        val docId = if (payload.has("document_id") && !payload.isNull("document_id")) payload.optLong("document_id") else null
        val now = Instant.now().toString()
        val cv = ContentValues().apply {
            if (docId != null) put("document_id", docId)
            put("url", url)
            put("title", title)
            put("notes", notes)
            put("created_at", now)
        }
        val id = writableDatabase.insert("bookmarks", null, cv)
        return JSONObject()
            .put("id", id)
            .put("document_id", docId ?: JSONObject.NULL)
            .put("url", url)
            .put("title", title)
            .put("notes", notes)
            .put("collection_id", JSONObject.NULL)
            .put("owner_id", "local")
            .put("created_at", now)
    }

    @Synchronized
    fun deleteBookmark(id: Long): Boolean {
        return writableDatabase.delete("bookmarks", "id = ?", arrayOf(id.toString())) > 0
    }

    private fun buildFtsMatchQuery(terms: List<String>): String {
        val safeTokens = terms
            .map { it.replace(Regex("[^\\p{L}\\p{N}_]"), "") }
            .filter { it.isNotEmpty() }
            .distinct()
            .take(12)
        return safeTokens.joinToString(" OR ") { "\"$it\"" }
    }

    private fun loadCandidateRows(vertical: String, positiveTerms: List<String> = emptyList()): List<DocRow> {
        if (vertical == "bookmarks") {
            val out = mutableListOf<DocRow>()
            readableDatabase.rawQuery(
                "SELECT id, url, title, notes, created_at FROM bookmarks ORDER BY id DESC",
                null,
            ).use { c ->
                while (c.moveToNext()) {
                    val url = c.getString(1)
                    val title = c.getString(2)
                    val notes = c.getString(3)
                    val domain = runCatching { URI(url).host.orEmpty() }.getOrDefault("bookmark")
                    out.add(
                        DocRow(
                            id = c.getLong(0),
                            url = url,
                            domain = domain,
                            title = title,
                            metaDescription = notes,
                            mainText = "$title\n$notes\n$url",
                            language = "en",
                            docType = "bookmarks",
                            fileType = null,
                            programmingLang = null,
                            symbols = JSONArray(),
                            wordCount = max(1, tokenize("$title $notes").size),
                            crawledAt = c.getString(4),
                        ),
                    )
                }
            }
            return out
        }
        val verticalClause = when (vertical) {
            "docs" -> "d.doc_type = 'docs'"
            "code" -> "(d.doc_type = 'code' OR d.programming_lang IS NOT NULL)"
            "documents" -> "d.doc_type = 'documents'"
            "web" -> "d.doc_type = 'web'"
            "images" -> "0 = 1"
            else -> ""
        }
        val ftsQuery = buildFtsMatchQuery(positiveTerms)
        if (ftsQuery.isNotEmpty() && (ftsMode == "fts5" || ftsMode == "fts4")) {
            val ftsRows = try {
                val ftsTable = if (ftsMode == "fts5") "documents_fts" else "documents_fts4"
                val idCol = if (ftsMode == "fts5") "f.rowid" else "f.docid"
                val extra = if (verticalClause.isNotEmpty()) "AND $verticalClause" else ""
                val sql = "SELECT d.id, d.url, d.domain, d.title, d.meta_description, d.main_text, " +
                    "d.language, d.doc_type, d.file_type, d.programming_lang, d.code_symbols, " +
                    "d.word_count, d.crawled_at FROM documents d JOIN $ftsTable f ON d.id = $idCol " +
                    "WHERE $ftsTable MATCH ? $extra LIMIT 250"
                val matched = mutableListOf<DocRow>()
                readableDatabase.rawQuery(sql, arrayOf(ftsQuery)).use { c ->
                    while (c.moveToNext()) {
                        matched.add(
                            DocRow(
                                id = c.getLong(0),
                                url = c.getString(1),
                                domain = c.getString(2),
                                title = c.getString(3),
                                metaDescription = c.getString(4),
                                mainText = c.getString(5),
                                language = c.getString(6) ?: "en",
                                docType = c.getString(7),
                                fileType = c.getString(8),
                                programmingLang = c.getString(9),
                                symbols = runCatching { JSONArray(c.getString(10)) }.getOrDefault(JSONArray()),
                                wordCount = max(1, c.getInt(11)),
                                crawledAt = c.getString(12),
                            ),
                        )
                    }
                }
                matched
            } catch (_: Exception) {
                null
            }
            if (ftsRows != null && ftsRows.isNotEmpty()) {
                return ftsRows
            }
        }
        val where = if (verticalClause.isNotEmpty()) "WHERE $verticalClause" else ""
        val out = mutableListOf<DocRow>()
        readableDatabase.rawQuery(
            "SELECT d.id, d.url, d.domain, d.title, d.meta_description, d.main_text, d.language, d.doc_type, " +
                "d.file_type, d.programming_lang, d.code_symbols, d.word_count, d.crawled_at FROM documents d $where",
            null,
        ).use { c ->
            while (c.moveToNext()) {
                out.add(
                    DocRow(
                        id = c.getLong(0),
                        url = c.getString(1),
                        domain = c.getString(2),
                        title = c.getString(3),
                        metaDescription = c.getString(4),
                        mainText = c.getString(5),
                        language = c.getString(6) ?: "en",
                        docType = c.getString(7),
                        fileType = c.getString(8),
                        programmingLang = c.getString(9),
                        symbols = runCatching { JSONArray(c.getString(10)) }.getOrDefault(JSONArray()),
                        wordCount = max(1, c.getInt(11)),
                        crawledAt = c.getString(12),
                    ),
                )
            }
        }
        return out
    }

    private fun parseQuery(raw: String): ParsedQuery {
        var remaining = raw.trim()
        val phrases = mutableListOf<String>()
        val phraseMatcher = Pattern.compile("\"([^\"]+)\"").matcher(remaining)
        while (phraseMatcher.find()) {
            phrases.add(phraseMatcher.group(1)!!.trim().lowercase(Locale.US))
        }
        remaining = phraseMatcher.replaceAll(" ")

        var siteInc = ""
        var siteExc = ""
        var lang = ""
        var prog = ""
        var vertOverride: String? = null
        val inTitle = mutableListOf<String>()
        val excluded = mutableListOf<String>()
        val positive = mutableListOf<String>()

        for (tok in remaining.split(Regex("\\s+")).filter { it.isNotBlank() }) {
            val low = tok.lowercase(Locale.US)
            when {
                low == "!code" -> vertOverride = "code"
                low == "!docs" -> vertOverride = "docs"
                low == "!bm" || low == "!bookmarks" -> vertOverride = "bookmarks"
                low == "!kw" || low == "!hyb" -> Unit
                low.startsWith("site:") -> siteInc = low.removePrefix("site:")
                low.startsWith("-site:") -> siteExc = low.removePrefix("-site:")
                low.startsWith("lang:") -> lang = low.removePrefix("lang:")
                low.startsWith("prog:") -> prog = low.removePrefix("prog:")
                low.startsWith("intitle:") -> inTitle.add(low.removePrefix("intitle:"))
                low.startsWith("-") && low.length > 1 -> excluded.add(low.removePrefix("-"))
                else -> positive.addAll(tokenize(low))
            }
        }
        return ParsedQuery(positive, phrases, inTitle, excluded, siteInc, siteExc, lang, prog, vertOverride)
    }

    private fun tryInstantAnswer(raw: String): JSONObject? {
        val q = raw.trim()
        val low = q.lowercase(Locale.US)
        if (q.isEmpty()) return null

        // UUID generator
        if (low == "uuid" || low == "uuid4") {
            return instant("developer", q, UUID.randomUUID().toString(), "Random UUID v4 generated on-device")
        }
        // Unix timestamp
        if (low == "unix now" || low == "timestamp now" || low == "epoch now") {
            val now = Instant.now()
            return instant("timestamp", q, now.epochSecond.toString(), "UTC: $now")
        }
        val tsMatch = Regex("^(?:timestamp|unix)\\s+(\\d{9,13})$").matchEntire(low)
        if (tsMatch != null) {
            val n = tsMatch.groupValues[1].toLong()
            val inst = if (tsMatch.groupValues[1].length >= 13) Instant.ofEpochMilli(n) else Instant.ofEpochSecond(n)
            return instant("timestamp", q, inst.atOffset(ZoneOffset.UTC).format(DateTimeFormatter.ISO_OFFSET_DATE_TIME), "Converted locally to UTC")
        }
        if (low == "today") {
            val today = LocalDate.now(ZoneOffset.UTC)
            return instant("date", q, today.toString(), today.dayOfWeek.name.lowercase(Locale.US).replaceFirstChar { it.uppercase() })
        }
        val daysUntil = Regex("^days\\s+until\\s+(\\d{4}-\\d{2}-\\d{2})$").matchEntire(low)
        if (daysUntil != null) {
            val target = runCatching { LocalDate.parse(daysUntil.groupValues[1]) }.getOrNull() ?: return null
            val diff = ChronoUnit.DAYS.between(LocalDate.now(ZoneOffset.UTC), target)
            return instant("date", q, "$diff days", "From today (UTC) to $target")
        }
        // SHA-256
        if (low.startsWith("sha256 ") && q.length > 7) {
            val payload = q.substring(7)
            val digest = MessageDigest.getInstance("SHA-256").digest(payload.toByteArray(StandardCharsets.UTF_8))
            val hex = digest.joinToString("") { "%02x".format(it) }
            return instant("developer", q, hex, "SHA-256 hex digest computed locally")
        }
        // HTTP status lookup
        val httpMatch = Regex("^http\\s+(\\d{3})$").matchEntire(low)
        if (httpMatch != null) {
            val code = httpMatch.groupValues[1].toInt()
            val desc = HTTP_STATUS_MAP[code] ?: "Standard HTTP status code"
            return instant("developer", q, "$code $desc", "Offline HTTP status reference")
        }
        // Color converter (#RRGGBB -> rgb + hsl)
        val hexMatch = Regex("^#([0-9a-f]{6})$").matchEntire(low)
        if (hexMatch != null) {
            val hex = hexMatch.groupValues[1]
            val r = hex.substring(0, 2).toInt(16)
            val g = hex.substring(2, 4).toInt(16)
            val b = hex.substring(4, 6).toInt(16)
            return instant("color", q, "rgb($r, $g, $b)", rgbToHslString(r, g, b))
        }
        // Percentage: "15% of 240"
        val pctMatch = Regex("^([0-9.]+)\\s*%\\s+of\\s+([0-9.]+)$").matchEntire(low)
        if (pctMatch != null) {
            val p = pctMatch.groupValues[1].toDoubleOrNull() ?: return null
            val base = pctMatch.groupValues[2].toDoubleOrNull() ?: return null
            val res = (p / 100.0) * base
            return instant("percentage", q, formatNum(res), "${formatNum(p)}% × ${formatNum(base)}")
        }
        val pctOfMatch = Regex("^([0-9.]+)\\s+as\\s+%\\s+of\\s+([0-9.]+)$").matchEntire(low)
        if (pctOfMatch != null) {
            val part = pctOfMatch.groupValues[1].toDoubleOrNull() ?: return null
            val whole = pctOfMatch.groupValues[2].toDoubleOrNull() ?: return null
            if (whole == 0.0) return null
            return instant("percentage", q, "${formatNum((part / whole) * 100.0)}%", "${formatNum(part)} / ${formatNum(whole)}")
        }
        // IPv4 CIDR
        val cidrMatch = Regex("^(\\d{1,3}(?:\\.\\d{1,3}){3})/(\\d{1,2})$").matchEntire(low)
        if (cidrMatch != null) {
            val parts = cidrMatch.groupValues[1].split('.').map { it.toInt() }
            val prefix = cidrMatch.groupValues[2].toInt()
            if (parts.all { it in 0..255 } && prefix in 0..32) {
                val ipLong = (parts[0].toLong() shl 24) or (parts[1].toLong() shl 16) or (parts[2].toLong() shl 8) or parts[3].toLong()
                val mask = if (prefix == 0) 0L else (0xFFFFFFFFL shl (32 - prefix)) and 0xFFFFFFFFL
                val network = ipLong and mask
                val broadcast = network or (mask.inv() and 0xFFFFFFFFL)
                val total = 1L shl (32 - prefix)
                val usable = if (prefix >= 31) total else max(0L, total - 2)
                return instant("network", q, "${longToIp(network)}/$prefix", "Broadcast ${longToIp(broadcast)} · $usable usable hosts")
            }
        }
        // Basic arithmetic expression evaluator (safe recursive descent, no eval)
        if (Regex("^[0-9.+\\-*/^()\\s]+$").matches(q) && q.any { it in "+-*/^" }) {
            val valNum = runCatching { evalExpr(q) }.getOrNull()
            if (valNum != null && valNum.isFinite()) {
                return instant("calculator", q, formatNum(valNum), "Evaluated locally without external APIs")
            }
        }
        return null
    }

    private fun instant(kind: String, expr: String, value: String, detail: String): JSONObject {
        return JSONObject()
            .put("kind", kind)
            .put("expression", expr)
            .put("value", value)
            .put("detail", detail)
    }

    private fun evalExpr(input: String): Double = ExprParser(input.replace(" ", "")).parse()

    private class ExprParser(private val s: String) {
        private var pos = 0

        fun parse(): Double {
            val res = parseExpr()
            if (pos != s.length) throw IllegalArgumentException("Trailing tokens")
            return res
        }

        private fun parseExpr(): Double {
            var x = parseTerm()
            while (pos < s.length) {
                when (s[pos]) {
                    '+' -> { pos += 1; x += parseTerm() }
                    '-' -> { pos += 1; x -= parseTerm() }
                    else -> return x
                }
            }
            return x
        }

        private fun parseTerm(): Double {
            var x = parsePower()
            while (pos < s.length) {
                when (s[pos]) {
                    '*' -> { pos += 1; x *= parsePower() }
                    '/' -> { pos += 1; x /= parsePower() }
                    else -> return x
                }
            }
            return x
        }

        private fun parsePower(): Double {
            val base = parseFactor()
            if (pos < s.length && s[pos] == '^') {
                pos += 1
                return base.pow(parsePower())
            }
            return base
        }

        private fun parseFactor(): Double {
            if (pos < s.length && s[pos] == '-') {
                pos += 1
                return -parseFactor()
            }
            if (pos < s.length && s[pos] == '(') {
                pos += 1
                val v = parseExpr()
                if (pos < s.length && s[pos] == ')') pos += 1
                return v
            }
            val start = pos
            while (pos < s.length && (s[pos].isDigit() || s[pos] == '.')) pos += 1
            if (start == pos) throw IllegalArgumentException("Bad expression")
            return s.substring(start, pos).toDouble()
        }
    }

    private fun formatNum(value: Double): String {
        return if (abs(value - value.toLong().toDouble()) < 1e-9 && abs(value) < 1e15) {
            value.toLong().toString()
        } else {
            "%.6f".format(Locale.US, value).trimEnd('0').trimEnd('.')
        }
    }

    private fun rgbToHslString(r: Int, g: Int, b: Int): String {
        val rf = r / 255.0
        val gf = g / 255.0
        val bf = b / 255.0
        val maxC = max(rf, max(gf, bf))
        val minC = min(rf, min(gf, bf))
        val l = (maxC + minC) / 2.0
        val d = maxC - minC
        val s = if (d == 0.0) 0.0 else d / (1.0 - abs(2.0 * l - 1.0))
        val h = when {
            d == 0.0 -> 0.0
            maxC == rf -> 60.0 * (((gf - bf) / d + 6.0) % 6.0)
            maxC == gf -> 60.0 * ((bf - rf) / d + 2.0)
            else -> 60.0 * ((rf - gf) / d + 4.0)
        }
        return "hsl(${h.roundToInt()}, ${(s * 100).roundToInt()}%, ${(l * 100).roundToInt()}%)"
    }

    private fun longToIp(v: Long): String =
        "${(v shr 24) and 0xFF}.${(v shr 16) and 0xFF}.${(v shr 8) and 0xFF}.${v and 0xFF}"

    private fun buildSnippet(text: String, terms: List<String>): String {
        val compact = text.replace(Regex("\\s+"), " ").trim()
        if (compact.length <= 220 || terms.isEmpty()) return compact.take(220)
        val lower = compact.lowercase(Locale.US)
        val idx = terms.mapNotNull { t -> lower.indexOf(t).takeIf { it >= 0 } }.minOrNull() ?: 0
        val start = max(0, idx - 60)
        val end = min(compact.length, start + 220)
        return (if (start > 0) "…" else "") + compact.substring(start, end) + (if (end < compact.length) "…" else "")
    }

    private fun highlightSegments(text: String, terms: List<String>): JSONArray {
        val arr = JSONArray()
        if (terms.isEmpty() || text.isEmpty()) {
            return arr.put(JSONObject().put("text", text).put("highlighted", false))
        }
        val escaped = terms.filter { it.length >= 2 }.distinct().sortedByDescending { it.length }
            .joinToString("|") { Pattern.quote(it) }
        if (escaped.isEmpty()) {
            return arr.put(JSONObject().put("text", text).put("highlighted", false))
        }
        val matcher = Pattern.compile("($escaped)", Pattern.CASE_INSENSITIVE).matcher(text)
        var cursor = 0
        while (matcher.find()) {
            if (matcher.start() > cursor) {
                arr.put(JSONObject().put("text", text.substring(cursor, matcher.start())).put("highlighted", false))
            }
            arr.put(JSONObject().put("text", matcher.group(1)!!).put("highlighted", true))
            cursor = matcher.end()
        }
        if (cursor < text.length) {
            arr.put(JSONObject().put("text", text.substring(cursor)).put("highlighted", false))
        }
        return arr
    }

    private fun tokenize(text: String): List<String> =
        Regex("[\\p{L}\\p{N}_]+").findAll(text.lowercase(Locale.US)).map { it.value }.toList()

    private fun countOccurrences(haystack: String, needle: String): Int {
        if (needle.isEmpty()) return 0
        var count = 0
        var idx = 0
        while (true) {
            val found = haystack.indexOf(needle, idx)
            if (found < 0) break
            count += 1
            idx = found + needle.length
        }
        return count
    }

    private fun extractCodeSymbols(code: String): List<String> {
        val pat = Regex("(?m)^\\s*(?:def|class|function|fun|struct|fn)\\s+([A-Za-z_][A-Za-z0-9_]*)")
        return pat.findAll(code).map { it.groupValues[1] }.distinct().take(20).toList()
    }

    private fun extractHtmlTitle(html: String): String =
        Regex("<title[^>]*>(.*?)</title>", setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL))
            .find(html)?.groupValues?.get(1)?.replace(Regex("\\s+"), " ")?.trim().orEmpty()

    private fun extractMetaDescription(html: String): String =
        Regex("<meta[^>]*name=[\"']description[\"'][^>]*content=[\"']([^\"']+)[\"']", RegexOption.IGNORE_CASE)
            .find(html)?.groupValues?.get(1)?.trim().orEmpty()

    private fun stripHtml(html: String): String {
        return html
            .replace(Regex("<(script|style|noscript)[^>]*>.*?</\\1>", setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL)), " ")
            .replace(Regex("<[^>]+>"), " ")
            .replace("&amp;", "&")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&quot;", "\"")
            .replace("&#39;", "'")
            .replace("&nbsp;", " ")
            .replace(Regex("\\s+"), " ")
            .trim()
    }

    private data class StarterDoc(
        val filename: String,
        val title: String,
        val docType: String,
        val fileType: String,
        val progLang: String?,
        val content: String,
    )

    private data class DocRow(
        val id: Long,
        val url: String,
        val domain: String,
        val title: String,
        val metaDescription: String,
        val mainText: String,
        val language: String,
        val docType: String,
        val fileType: String?,
        val programmingLang: String?,
        val symbols: JSONArray,
        val wordCount: Int,
        val crawledAt: String,
    ) {
        val lowerTitle: String = title.lowercase(Locale.US)
        val lowerText: String = mainText.lowercase(Locale.US)
    }

    private data class ParsedQuery(
        val positiveTerms: List<String>,
        val phrases: List<String>,
        val inTitleTerms: List<String>,
        val excludedTerms: List<String>,
        val siteInclude: String,
        val siteExclude: String,
        val langFilter: String,
        val progFilter: String,
        val verticalOverride: String?,
    )

    private data class ScoredDoc(
        val row: DocRow,
        val score: Double,
        val bm25: Double,
        val titleRatio: Double,
        val phraseMatch: Boolean,
        val termBreakdown: JSONArray,
    )

    companion object {
        const val APP_VERSION = "1.1.0"
        private const val DB_NAME = "pse_local.db"
        private const val DB_VERSION = 1

        private val HTTP_STATUS_MAP = mapOf(
            200 to "OK",
            201 to "Created",
            204 to "No Content",
            301 to "Moved Permanently",
            302 to "Found",
            304 to "Not Modified",
            400 to "Bad Request",
            401 to "Unauthorized",
            403 to "Forbidden",
            404 to "Not Found",
            409 to "Conflict",
            429 to "Too Many Requests",
            500 to "Internal Server Error",
            502 to "Bad Gateway",
            503 to "Service Unavailable",
        )
    }
}
