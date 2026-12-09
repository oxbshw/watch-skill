"""AREC (Agent Recording) 1.4: export bundles, read leniently, import.

AREC is the Markdown recording format published at arecformat.org under
CC0. Writing it lets any agent that reads AREC read our recordings;
reading it lets their recordings join this index.
"""

from watch_skill.arec.ingest import ArecImport, import_arec
from watch_skill.arec.read import ArecDocument, read_arec
from watch_skill.arec.write import SPEC_VERSION, ArecExport, export_arec

__all__ = [
    "SPEC_VERSION",
    "ArecDocument",
    "ArecExport",
    "ArecImport",
    "export_arec",
    "import_arec",
    "read_arec",
]
