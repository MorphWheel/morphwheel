"""The builtin PDF tools: pypdf and PDFium behind the public plugin API (RD-63, RD-69).

Written like a third-party plugin against ``morphwheel.plugins.api`` 0.2. Workers import it through
the manifest's ``entry``; the GUI never does. It only reads its inputs, and it closes every one of
them before ``convert`` returns.

**Combine** (``combine``): every input, in the order given, becomes pages of one PDF.
**PDF** (``pdf``) is the same for one image: one rule for every image that becomes a PDF
(RD-70).

- **A PDF's pages are copied**, not rendered and not re-encoded, with its bookmarks. The source's
  document information (author, title) is not carried over: the result names its producer only.
- **A JPEG is embedded as the file's own bytes** (``DCTDecode``), so nothing is re-encoded. Its
  EXIF orientation is applied by the page's matrix, and its color profile travels with it. This
  holds for grey and RGB JPEGs; a CMYK one goes the re-encoding way below.
- **An image from a lossless format** (PNG, BMP, TIFF, GIF) is stored lossless (``FlateDecode``):
  1-bit stays 1-bit, grey stays grey, anything else is RGB. Transparency goes on white, as for
  every PDF and JPG Morphwheel makes (phase-2 §3.3).
- **An image from a lossy format** (WebP, AVIF, HEIC, a CMYK JPEG) is stored as a JPEG at the
  JPG quality setting.
- **The page has the image's shape.** Its size comes from the resolution the image declares (96
  dpi when it declares none), and a page larger than ``PAGE_BOX`` (the larger of A4 and Letter
  each way, turned to the image) is scaled down to fit it. A page is never scaled up. So a
  300 dpi scan of an A4 sheet is an A4 page, and a phone photo fills a sheet instead of being
  a meter wide.
- **A PDF that is encrypted is refused** (``PasswordProtectedError``), also when it opens
  without a password: the result would be the same pages with the protection gone.
- Animated images are refused, as everywhere (phase-2 §3.3).

**Pages** (``pages_jpeg``, ``pages_png``): every page of one PDF is rendered by PDFium, the
renderer Chrome and Edge use, and written through ``ctx.next_output()``.

- ``page_dpi`` (default 150, kept within 50 to 600) sets the resolution; the images declare it,
  so combining them again gives pages of the original size.
- **A very large page is rendered at a lower resolution**, never refused: at most
  ``MAX_PAGE_PIXELS`` a page.
- A PDF that opens without a password is rendered, as any viewer shows it. One that needs a
  password is refused.
- A PDF of more than ``MAX_PAGES`` pages is refused before anything is written
  (``TooManyPagesError``): a small file can declare any number of pages.

**Preview** (``preview``): the first page of a file as a small PNG, for the Combine window.
Nothing is written.

Every failure that one input causes names that input, so the toast can.

**The libraries are loaded when a task needs them**, never when this module is imported:
``combine`` brings in pypdf and ``pages`` brings in PDFium, each on its first task. A worker
that only converts images starts as fast as before, and a build whose PDFium file is missing
or blocked still converts images: only the PDF task fails, and says why in the log.
"""

from __future__ import annotations

from pathlib import Path

from morphwheel.plugins.api import ConversionContext, ConversionError


class PdfConverter:
    def convert(self, ctx: ConversionContext) -> None:
        target = ctx.target_id
        if target in ("combine", "pdf"):
            from morphwheel.builtin.pdf_tools.combine import combine

            combine(ctx)
        elif target in ("pages_jpeg", "pages_png"):
            from morphwheel.builtin.pdf_tools.pages import pages

            pages(ctx, target.removeprefix("pages_"))
        else:
            raise ConversionError(f"Unknown target {target!r}")
        ctx.progress(1.0)

    def preview(self, path: Path, max_side: int) -> tuple[bytes, int]:
        from morphwheel.builtin.pdf_tools.preview import preview

        return preview(path, max_side)
