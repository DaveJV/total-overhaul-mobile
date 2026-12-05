"""Read-only inventory of an OpenMW profile.

The module models the engine's virtual file system (VFS) lookup and the
content-file (plugin) discovery path well enough to account for every loose
file and archive member without modifying sources.  Normalization rules are
derived from the pinned engine sources cited in ``src/inventory/lookup.py``.
"""

from .config import ConfigModel, parse_config_file
from .kinds import classify_extension
from .lookup import normalize_lookup_key, target_fold_key

__all__ = [
    "ConfigModel",
    "classify_extension",
    "normalize_lookup_key",
    "parse_config_file",
    "target_fold_key",
]
