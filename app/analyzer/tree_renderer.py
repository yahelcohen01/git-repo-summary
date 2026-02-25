"""Convert a flat list of TreeEntry to a human-readable directory tree string."""

from collections import defaultdict

from app.github.models import TreeEntry


def render_tree(entries: list[TreeEntry], max_tokens: int = 2000) -> str:
    """Render filtered tree entries as a visual directory tree.

    Tries progressively shallower depth limits if the output exceeds max_tokens.
    """
    for depth_limit in (3, 2, 1):
        result = _render(entries, depth_limit=depth_limit)
        if _token_estimate(result) <= max_tokens:
            return result
    # Last resort: just list root-level items
    return _render(entries, depth_limit=1)


def _token_estimate(text: str) -> int:
    return len(text) // 4


def _render(entries: list[TreeEntry], depth_limit: int) -> str:
    # Build a nested dict: path_parts → {name: children|None}
    # We only care about blobs (files) for leaf nodes; dirs are inferred.
    tree: dict = {}

    for entry in entries:
        # Skip explicit directory entries — directories are inferred from blob paths
        if entry.type != "blob":
            continue

        parts = entry.path.split("/")
        depth = len(parts) - 1  # 0-based file depth

        if depth > depth_limit:
            # Represent only up to depth_limit directory
            parts = parts[: depth_limit + 1]
            # Mark last segment as a truncated placeholder
            _insert(tree, parts, truncated=True)
        else:
            _insert(tree, parts, truncated=False)

    lines: list[str] = []
    _walk(tree, lines, prefix="", depth_limit=depth_limit)
    return "\n".join(lines)


def _insert(tree: dict, parts: list[str], *, truncated: bool) -> None:
    node = tree
    for part in parts[:-1]:
        existing = node.get(part)
        if not isinstance(existing, dict):
            # Either missing or was previously set as a file (None) — promote to dir
            node[part] = {}
        node = node[part]
    leaf = parts[-1]
    if leaf not in node:
        node[leaf] = {"__truncated__": truncated} if truncated else None
    elif truncated and isinstance(node[leaf], dict):
        node[leaf]["__truncated__"] = True


def _walk(node: dict, lines: list[str], prefix: str, depth_limit: int) -> None:
    # Separate actual directories (dict values that are dicts) from files (None)
    dirs = {k: v for k, v in node.items() if isinstance(v, dict) and k != "__truncated__"}
    files = [k for k, v in node.items() if v is None]

    items = sorted(dirs.keys()) + sorted(files)
    total = len(items)

    for i, name in enumerate(items):
        is_last = i == total - 1
        connector = "└── " if is_last else "├── "
        extension = "    " if is_last else "│   "

        if name in dirs:
            child = dirs[name]
            is_truncated = child.get("__truncated__", False) if isinstance(child, dict) else False
            child_items = {k: v for k, v in child.items() if k != "__truncated__"} if isinstance(child, dict) else {}
            count_under = _count_items(child_items)

            lines.append(f"{prefix}{connector}{name}/")

            if is_truncated:
                dominant = _dominant_extension(child_items)
                dom_str = f" (mostly {dominant})" if dominant else ""
                lines.append(f"{prefix}{extension}    └── ... and {count_under} more files{dom_str}")
            else:
                _apply_collapse(child_items, lines, prefix + extension, depth_limit, name)
        else:
            lines.append(f"{prefix}{connector}{name}")


def _apply_collapse(
    node: dict, lines: list[str], prefix: str, depth_limit: int, dir_name: str
) -> None:
    files = [k for k, v in node.items() if v is None]
    dirs = {k: v for k, v in node.items() if isinstance(v, dict) and k != "__truncated__"}
    all_items = sorted(dirs.keys()) + sorted(files)
    total = len(all_items)

    if total <= 10:
        _walk(node, lines, prefix, depth_limit)
        return

    # Decide how many to show
    show_count = 8 if total <= 30 else 5
    shown = all_items[:show_count]
    hidden_count = total - show_count

    for i, name in enumerate(shown):
        is_last = (i == len(shown) - 1) and hidden_count == 0
        connector = "└── " if is_last else "├── "
        extension = "    " if is_last else "│   "

        if name in dirs:
            lines.append(f"{prefix}{connector}{name}/")
            child = dirs[name]
            _apply_collapse(child, lines, prefix + extension, depth_limit, name)
        else:
            lines.append(f"{prefix}{connector}{name}")

    if hidden_count > 0:
        dominant = _dominant_extension(node)
        dom_str = f" (mostly {dominant})" if dominant and total > 30 else ""
        lines.append(f"{prefix}└── ... and {hidden_count} more files{dom_str}")


def _count_items(node: dict) -> int:
    count = 0
    for k, v in node.items():
        if k == "__truncated__":
            continue
        count += 1
        if isinstance(v, dict):
            count += _count_items(v)
    return count


def _dominant_extension(node: dict) -> str | None:
    ext_counts: dict[str, int] = defaultdict(int)
    _collect_extensions(node, ext_counts)
    if not ext_counts:
        return None
    dominant = max(ext_counts, key=lambda k: ext_counts[k])
    return dominant if ext_counts[dominant] > 1 else None


def _collect_extensions(node: dict, counts: dict) -> None:
    for k, v in node.items():
        if k == "__truncated__":
            continue
        if v is None:
            dot = k.rfind(".")
            if dot != -1:
                counts[k[dot:].lower()] += 1
        elif isinstance(v, dict):
            _collect_extensions(v, counts)
