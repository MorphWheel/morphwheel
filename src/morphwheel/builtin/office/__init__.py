"""The builtin Office converter: Word, Excel and PowerPoint files to PDF through the user's own
Microsoft Office (RD-63, RD-65, RD-71).

``plugin.toml`` is what the GUI reads. ``converter.py`` is imported in worker processes only (R5),
and it brings in comtypes only when a task needs Office.
"""
