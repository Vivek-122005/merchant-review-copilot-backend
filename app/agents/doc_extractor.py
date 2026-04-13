from __future__ import annotations

import io
import re
from pathlib import Path

import fitz

from app.schemas import DocAgentResult, ExtractedRegistrationId

try:
    import pytesseract
    from PIL import Image
except ImportError:  # pragma: no cover - optional until dependencies are installed
    pytesseract = None
    Image = None


PAN_PATTERN = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
GST_PATTERN = re.compile(r"\b[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_PATTERN = re.compile(r"(?:\+91[\s-]?)?[6-9]\d{9}\b")
ADDRESS_PATTERN = re.compile(
    r"(?i)(?:address|registered office|office)\s*[:\-]?\s*(.+?)(?:\n|email|phone|gst|pan|$)"
)
BUSINESS_TYPE_PATTERN = re.compile(
    r"(?i)(?:business\s+type|industry|category|nature of business)\s*[:\-]?\s*([^\n]+)"
)


class DocExtractorAgent:
    agent_name = "doc_extractor"

    def run(self, file_paths: list[str]) -> DocAgentResult:
        extracted_chunks: list[str] = []
        warnings: list[str] = []

        for file_path in file_paths:
            path = Path(file_path)
            if not path.exists():
                warnings.append(f"File not found: {file_path}")
                continue
            text = self._extract_text(path)
            if text:
                extracted_chunks.append(text)
            else:
                warnings.append(f"No text extracted from {path.name}")

        merged_text = "\n".join(chunk for chunk in extracted_chunks if chunk).strip()
        evidence = [self._normalize_whitespace(chunk) for chunk in extracted_chunks[:5]]

        business_name = self._extract_business_name(merged_text)
        registration_ids = self._extract_registration_ids(merged_text)
        address = self._extract_first_match(ADDRESS_PATTERN, merged_text)
        email = self._extract_first_match(EMAIL_PATTERN, merged_text)
        phone = self._extract_first_match(PHONE_PATTERN, merged_text)
        business_type = self._extract_first_match(BUSINESS_TYPE_PATTERN, merged_text)

        confidence = self._score_confidence(
            business_name=business_name,
            registration_ids=registration_ids,
            address=address,
            email=email,
            phone=phone,
            business_type=business_type,
            has_text=bool(merged_text),
        )

        if not merged_text:
            warnings.append("Document extraction returned empty text across all files.")

        return DocAgentResult(
            agent_name=self.agent_name,
            confidence=confidence,
            raw_evidence=evidence,
            warnings=warnings,
            business_name=business_name,
            registration_ids=registration_ids,
            address=address,
            contact_email=email,
            contact_phone=phone,
            declared_business_type=business_type,
            source_files=file_paths,
        )

    def _extract_text(self, path: Path) -> str:
        if path.suffix.lower() == ".pdf":
            pdf_text = self._extract_pdf_text(path)
            if pdf_text.strip():
                return pdf_text
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".tiff", ".bmp", ".pdf"}:
            return self._extract_with_ocr(path)
        return path.read_text(encoding="utf-8", errors="ignore")

    def _extract_pdf_text(self, path: Path) -> str:
        with fitz.open(path) as document:
            pages = [page.get_text("text") for page in document]
        return "\n".join(page for page in pages if page)

    def _extract_with_ocr(self, path: Path) -> str:
        if not pytesseract or not Image:
            return ""
        if path.suffix.lower() == ".pdf":
            return self._extract_pdf_with_ocr(path)
        with Image.open(path) as image:
            return pytesseract.image_to_string(image)

    def _extract_pdf_with_ocr(self, path: Path) -> str:
        if not pytesseract or not Image:
            return ""

        ocr_pages: list[str] = []
        with fitz.open(path) as document:
            for page in document:
                pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2))
                with Image.open(io.BytesIO(pixmap.tobytes("png"))) as image:
                    text = pytesseract.image_to_string(image)
                if text.strip():
                    ocr_pages.append(text)
        return "\n".join(ocr_pages)

    def _extract_business_name(self, text: str) -> str | None:
        if not text:
            return None
        labelled = re.search(
            r"(?im)^(?:business name|legal name|merchant name)\s*[:\-]?\s*([^\n]+)$",
            text,
        )
        if labelled:
            return self._normalize_whitespace(labelled.group(1))

        for line in text.splitlines():
            line = line.strip()
            if len(line) < 4 or len(line) > 120:
                continue
            if any(token in line.lower() for token in ("invoice", "statement", "application", "address", "email")):
                continue
            uppercase_ratio = sum(char.isupper() for char in line if char.isalpha()) / max(
                1, sum(char.isalpha() for char in line)
            )
            if uppercase_ratio > 0.6:
                return line.title()
        return None

    def _extract_registration_ids(self, text: str) -> list[ExtractedRegistrationId]:
        seen: set[tuple[str, str]] = set()
        results: list[ExtractedRegistrationId] = []
        for value in PAN_PATTERN.findall(text):
            key = ("PAN", value)
            if key not in seen:
                seen.add(key)
                results.append(ExtractedRegistrationId(id_type="PAN", value=value))
        for value in GST_PATTERN.findall(text):
            key = ("GST", value)
            if key not in seen:
                seen.add(key)
                results.append(ExtractedRegistrationId(id_type="GST", value=value))
        return results

    def _extract_first_match(self, pattern: re.Pattern[str], text: str) -> str | None:
        if not text:
            return None
        match = pattern.search(text)
        if not match:
            return None
        value = match.group(1) if match.lastindex else match.group(0)
        normalized = self._normalize_whitespace(value)
        return normalized or None

    def _normalize_whitespace(self, text: str) -> str:
        return re.sub(r"\s+", " ", text).strip()

    def _score_confidence(
        self,
        *,
        business_name: str | None,
        registration_ids: list[ExtractedRegistrationId],
        address: str | None,
        email: str | None,
        phone: str | None,
        business_type: str | None,
        has_text: bool,
    ) -> float:
        if not has_text:
            return 0.0

        found_fields = sum(
            [
                bool(business_name),
                bool(registration_ids),
                bool(address),
                bool(email or phone),
                bool(business_type),
            ]
        )
        return round(min(found_fields / 5, 1.0), 2)
