"""Schutzgrenzen und Schwellen an einer Stelle."""
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_PAGES = 300
MAX_UNZIPPED_BYTES = 250 * 1024 * 1024
MAX_ZIP_ENTRIES = 5000
TIMEOUT_SECONDS = 900
MAX_WORKER_BYTES = 4 * 1024 ** 3
MAX_REPORT_IMAGES = 20

MAX_MAIL_PARTS = 200
MAX_MAIL_FILES = 50
MAX_MAIL_DEPTH = 5            # Mail in Mail
MAX_HTML_CHARS = 5_000_000
MAX_HTML_ELEMENTS = 100_000
MAX_CSS_RULES = 5000
MAX_CSS_CHECKS = 1_000_000     # Vergleiche zwischen Regeln und Elementen
MAIL_PREVIEW_CHARS = 250      # verborgener Vorschautext am Anfang, bis hier nur Hinweis
MAIL_EXTRA_WORDS = 20         # so viele Wörter darf die Textfassung zusätzlich haben

RENDER_SCALE = 2.0            # 144 dpi
MAX_RENDER_PIXELS = 12_000_000
MIN_CONTRAST = 24             # 0..255, darunter gilt Text als unsichtbar
MIN_FONT_PT = 2.5
HIDDEN_MIN_CHARS = 10         # ab hier Quarantäne, darunter nur Hinweis

OCR_SCALE = 200 / 72          # 200 dpi
OCR_GOOD = 0.75               # Anteil plausibler Wörter, ab dem ein Scan als lesbar gilt
OCR_AGREE = 0.8               # Mindestübereinstimmung zweier Lesungen eines Scans
MAX_OCR_ANGLES = 4            # Drehlagen je Seite
MAX_OCR_IMAGES = 200          # Bilder je DOCX
MAX_IMAGE_PIXELS = 60_000_000
MAX_OCR_PIXELS = 16_000_000
MAX_FRAMES = 50
MAX_SCALE_READS = 12          # Lesungen verkleinerter Fassungen je Bild
