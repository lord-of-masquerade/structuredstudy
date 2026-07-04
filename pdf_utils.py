"""PDF text extraction for syllabus uploads."""

from pypdf import PdfReader


def extract_pdf_text(file_obj):
    """Extract all text from an uploaded PDF file-like object."""
    reader = PdfReader(file_obj)
    pages_text = []
    for page in reader.pages:
        text = page.extract_text() or ""
        pages_text.append(text)
    return "\n".join(pages_text).strip()
