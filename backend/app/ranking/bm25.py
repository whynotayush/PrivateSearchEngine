"""Exact BM25 mathematical scoring with term-level explanation telemetry."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TermScoreDetail:
    """Computed BM25 contribution for a single query term in a document."""

    term: str
    term_frequency: int
    title_frequency: int
    headings_frequency: int
    document_frequency: int
    idf: float
    bm25_component: float


class BM25Scorer:
    """Okapi BM25 scorer with Robertson-Sparck Jones smooth IDF.

    Formula:
        IDF(q_i) = ln(1 + (N - df(q_i) + 0.5) / (df(q_i) + 0.5))
        BM25(q, d) = sum_i IDF(q_i) * (TF(q_i, d) * (k1 + 1))
                     / (TF(q_i, d) + k1 * (1 - b + b * |d| / avgdl))
    """

    def __init__(self, *, k1: float = 1.2, b: float = 0.75) -> None:
        if k1 < 0:
            raise ValueError("BM25 k1 must be non-negative")
        if not 0.0 <= b <= 1.0:
            raise ValueError("BM25 b must be between 0.0 and 1.0")
        self.k1 = k1
        self.b = b

    @staticmethod
    def compute_idf(total_documents: int, document_frequency: int) -> float:
        """Compute smooth non-negative Robertson-Sparck Jones IDF."""
        if total_documents <= 0 or document_frequency <= 0:
            return 0.0
        numerator = total_documents - document_frequency + 0.5
        denominator = document_frequency + 0.5
        return math.log(1.0 + max(0.0, numerator) / denominator)

    def score_term(
        self,
        *,
        term: str,
        tf: int,
        df: int,
        doc_length: int,
        avg_doc_length: float,
        total_documents: int,
        title_tf: int = 0,
        headings_tf: int = 0,
    ) -> TermScoreDetail:
        """Compute exact BM25 score contribution for a single term."""
        idf = self.compute_idf(total_documents, df)
        if tf <= 0 or idf <= 0.0:
            return TermScoreDetail(
                term=term,
                term_frequency=tf,
                title_frequency=title_tf,
                headings_frequency=headings_tf,
                document_frequency=df,
                idf=round(idf, 6),
                bm25_component=0.0,
            )

        safe_avgdl = avg_doc_length if avg_doc_length > 0.0 else max(1.0, float(doc_length))
        length_norm = 1.0 - self.b + self.b * (float(doc_length) / safe_avgdl)
        denominator = float(tf) + self.k1 * max(1e-9, length_norm)
        component = idf * ((float(tf) * (self.k1 + 1.0)) / denominator)

        return TermScoreDetail(
            term=term,
            term_frequency=tf,
            title_frequency=title_tf,
            headings_frequency=headings_tf,
            document_frequency=df,
            idf=round(idf, 6),
            bm25_component=round(component, 6),
        )

    def score_term_bm25f(
        self,
        *,
        term: str,
        tf: int,
        df: int,
        doc_length: int,
        avg_doc_length: float,
        total_documents: int,
        title_tf: int = 0,
        headings_tf: int = 0,
        title_length: int = 0,
        avg_title_length: float = 0.0,
        headings_length: int = 0,
        avg_headings_length: float = 0.0,
        body_weight: float = 1.0,
        headings_weight: float = 2.0,
        title_weight: float = 3.0,
        b_headings: float = 0.5,
        b_title: float = 0.35,
    ) -> TermScoreDetail:
        """Compute BM25F field-weighted pseudo-TF saturation (Robertson & Zaragoza 2009)."""
        idf = self.compute_idf(total_documents, df)
        if (tf <= 0 and title_tf <= 0 and headings_tf <= 0) or idf <= 0.0:
            return TermScoreDetail(
                term=term,
                term_frequency=tf,
                title_frequency=title_tf,
                headings_frequency=headings_tf,
                document_frequency=df,
                idf=round(idf, 6),
                bm25_component=0.0,
            )

        pseudo_tf = 0.0
        if tf > 0:
            safe_avgdl = avg_doc_length if avg_doc_length > 0.0 else max(1.0, float(doc_length))
            norm_body = 1.0 - self.b + self.b * (float(doc_length) / safe_avgdl)
            pseudo_tf += body_weight * (float(tf) / max(1e-9, norm_body))
        if headings_tf > 0:
            safe_avgh = (
                avg_headings_length
                if avg_headings_length > 0.0
                else max(1.0, float(headings_length))
            )
            norm_h = 1.0 - b_headings + b_headings * (float(headings_length) / safe_avgh)
            pseudo_tf += headings_weight * (float(headings_tf) / max(1e-9, norm_h))
        if title_tf > 0:
            safe_avgt = (
                avg_title_length if avg_title_length > 0.0 else max(1.0, float(title_length))
            )
            norm_t = 1.0 - b_title + b_title * (float(title_length) / safe_avgt)
            pseudo_tf += title_weight * (float(title_tf) / max(1e-9, norm_t))

        component = idf * ((pseudo_tf * (self.k1 + 1.0)) / (pseudo_tf + max(1e-9, self.k1)))
        return TermScoreDetail(
            term=term,
            term_frequency=tf,
            title_frequency=title_tf,
            headings_frequency=headings_tf,
            document_frequency=df,
            idf=round(idf, 6),
            bm25_component=round(component, 6),
        )
