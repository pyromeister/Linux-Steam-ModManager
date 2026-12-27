"""Central resource limits for downloads, archive extraction and subprocesses.

The limits are deliberately generous: large texture packs and overhaul mods
are routinely several gigabytes. They exist to stop runaway downloads, zip
bombs and hung extractors, not to restrict normal mods.
"""

GiB = 1024 ** 3
MiB = 1024 ** 2

# Downloads
MAX_MOD_DOWNLOAD = 16 * GiB          # Nexus mod files and collection items
MAX_FRAMEWORK_DOWNLOAD = 256 * MiB   # BepInEx, SMAPI, script extenders
MAX_COLLECTION_PACKAGE = 256 * MiB   # collection.json plus the curator's bundled files
MAX_COLLECTION_MANIFEST = 64 * MiB   # collection.json itself, unpacked

# Archive extraction
MAX_ARCHIVE_MEMBERS = 200_000
MAX_EXTRACTED_TOTAL = 64 * GiB
DISK_SPACE_RESERVE = 512 * MiB       # keep this much free after extracting

# Subprocesses
UNRAR_TIMEOUT = 30 * 60              # seconds; large RARs on an SD card are slow
REDMOD_TIMEOUT = 20 * 60             # seconds; REDmod deploy of many mods under Proton


class LimitExceededError(RuntimeError):
    """A download or archive exceeds a resource limit. The message is user-facing."""


def format_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"
