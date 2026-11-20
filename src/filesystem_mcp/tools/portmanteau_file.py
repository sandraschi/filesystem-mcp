import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any, Literal

from ..concurrency import file_manager
from .utils import (
    MUTATING,
    _clarification_response,
    _error_response,
    _format_file_size,
    _get_app,
    _safe_resolve_path,
    _success_response,
)

logger = logging.getLogger(__name__)


@_get_app().tool(annotations=MUTATING, version="2.3.0")
async def file_ops(
    operation: Literal[
        "read_file",
        "write_file",
        "edit_file",
        "delete_file",
        "move_file",
        "copy_file",
        "read_file_lines",
        "read_multiple_files",
        "file_exists",
        "get_file_info",
        "head_file",
        "tail_file",
        "undo_edit",
        "get_file_hash",
        "append_file",
        "touch_file",
        "compress",
        "decompress",
    ]
    | None = None,
    path: str | None = None,
    content: str | None = None,
    encoding: str = "utf-8",
    old_string: str | None = None,  # canonical name
    new_string: str | None = None,  # canonical name
    old_str: str | None = None,  # alias: accepted from Claude str_replace tool
    new_str: str | None = None,  # alias: accepted from Claude str_replace tool
    file_paths: list[str] | None = None,
    destination_path: str | None = None,
    overwrite: bool = False,
    offset: int = 0,
    limit: int | None = None,
    lines: int = 10,
    check_type: Literal["file", "any"] = "file",
    follow_symlinks: bool = True,
    include_content: bool = False,
    max_content_size: int = 1048576,
    create_parents: bool = True,
    no_backup: bool = False,
    max_file_size_mb: float = 10.0,
    allow_multiple: bool = False,
    replace_all: bool = False,
    is_regex: bool = False,
    ignore_whitespace: bool = False,
    replacements: list[dict] | None = None,
    hash_algorithm: Literal["md5", "sha256", "sha1"] = "sha256",
    ensure_newline: bool = True,
    archive_format: Literal["zip", "tar", "gztar"] = "zip",
) -> dict[str, Any]:
    """Comprehensive file system operations with concurrency-safe writes.

    Operations: read_file, write_file, edit_file, delete_file, move_file, copy_file,
    read_file_lines, read_multiple_files, file_exists, get_file_info,
    head_file, tail_file, undo_edit, get_file_hash, append_file, touch_file,
    compress, decompress.

    Line indexing: read_file_lines `offset` is a 0-based line index
    (0 = first line of the file). The response echoes offset/limit plus
    first_line_number (1-based number of the first returned line, null when
    empty) so callers can chain pages via next_steps without guessing.

    Write operations (write_file, edit_file, move_file, copy_file) use per-path
    asyncio.Lock + atomic os.replace() to prevent corruption under concurrent access.

    Args: See Parameters block.

    ## Return Format
    {"success": bool, "action": str, "message": str, "result": {...}}
    - success: whether the operation succeeded
    - action: the operation performed (e.g. "read_file")
    - message: natural-language summary for the user
    - result: operation-specific payload (file content, info dict, moved path, etc.)
    On failure, returns {"success": false, "error": str, "error_type": str, "suggestions": [...]}.

    ## Examples
    file_ops(operation="read_file", path="C:/Users/me/notes.md")
    file_ops(operation="write_file", path="D:/data/out.txt", content="hello")
    file_ops(operation="edit_file", path="D:/data/app.py", old_string="foo", new_string="bar")
    file_ops(operation="copy_file", path="a.txt", destination_path="b.txt")
    """
    try:
        # Resolve parameter aliases: Claude's built-in str_replace tool passes old_str/new_str
        # We accept both forms so Windows paths work correctly without re-routing through bash
        if old_str is not None and old_string is None:
            old_string = old_str
        if new_str is not None and new_string is None:
            new_string = new_str

        if not operation:
            return _clarification_response(
                ambiguities=["operation not specified"],
                options={
                    "available": [
                        "read_file",
                        "write_file",
                        "edit_file",
                        "delete_file",
                        "move_file",
                        "read_file_lines",
                        "read_multiple_files",
                        "file_exists",
                        "get_file_info",
                        "head_file",
                        "tail_file",
                    ]
                },
            )

        # Check required params for common operations
        if (
            operation
            in [
                "read_file",
                "write_file",
                "edit_file",
                "delete_file",
                "move_file",
                "copy_file",
                "read_file_lines",
                "file_exists",
                "get_file_info",
                "head_file",
                "tail_file",
                "undo_edit",
                "get_file_hash",
                "append_file",
                "touch_file",
                "compress",
                "decompress",
            ]
            and not path
        ):
            return _clarification_response(
                ambiguities=[f"path required for {operation}"],
                suggested_questions=[f"What file path should be used for {operation}?"],
            )

        if operation == "read_file":
            assert path is not None  # narrowed by the not-path guard above
            return await _read_file(path, encoding)
        elif operation == "write_file":
            if path is None or content is None:
                return _clarification_response(
                    ambiguities=["path and content both required for write_file"],
                    suggested_questions=["What content should be written to the file?"],
                )
            return await _write_file(path, content, encoding, create_parents, no_backup)
        elif operation == "edit_file":
            if not replacements and (not old_string or new_string is None):
                return _clarification_response(
                    ambiguities=["old_string and new_string (or replacements list) required for edit_file"],
                    suggested_questions=[
                        "What text should be replaced?",
                        "What should it be replaced with?",
                    ],
                )
            assert path is not None  # narrowed by the not-path guard above
            return await _edit_file(
                path,
                old_string,
                new_string,
                encoding,
                no_backup,
                allow_multiple or replace_all,
                is_regex,
                ignore_whitespace,
                replacements,
            )
        elif operation == "undo_edit":
            assert path is not None  # narrowed by the not-path guard above
            return await _undo_edit(path)
        elif operation == "delete_file":
            assert path is not None  # narrowed by the not-path guard above
            return await _delete_file(path)
        elif operation == "move_file":
            if not destination_path:
                return _clarification_response(
                    ambiguities=["destination_path required for move_file"],
                    suggested_questions=["Where should the file be moved to?"],
                )
            assert path is not None  # narrowed by the not-path guard above
            return await _move_file(path, destination_path, overwrite)
        elif operation == "copy_file":
            if not destination_path:
                return _clarification_response(
                    ambiguities=["destination_path required for copy_file"],
                    suggested_questions=["Where should the file be copied to?"],
                )
            assert path is not None  # narrowed by the not-path guard above
            return await _copy_file(path, destination_path, overwrite, create_parents)
        elif operation == "read_file_lines":
            assert path is not None  # narrowed by the not-path guard above
            return await _read_file_lines(path, offset, limit, encoding)
        elif operation == "read_multiple_files":
            if not file_paths:
                return _clarification_response(
                    ambiguities=["file_paths list required for read_multiple_files"],
                    suggested_questions=["What list of file paths should be read?"],
                )
            return await _read_multiple_files(file_paths, encoding, max_file_size_mb)
        elif operation == "file_exists":
            assert path is not None  # narrowed by the not-path guard above
            return await _file_exists(path, check_type, follow_symlinks)
        elif operation == "get_file_info":
            assert path is not None  # narrowed by the not-path guard above
            return await _get_file_info(path, follow_symlinks, include_content, max_content_size)
        elif operation == "head_file":
            assert path is not None  # narrowed by the not-path guard above
            return await _head_file(path, lines, encoding)
        elif operation == "tail_file":
            assert path is not None  # narrowed by the not-path guard above
            return await _tail_file(path, lines, encoding)
        elif operation == "get_file_hash":
            assert path is not None  # narrowed by the not-path guard above
            return await _get_file_hash(path, hash_algorithm)
        elif operation == "append_file":
            if path is None or content is None:
                return _clarification_response(
                    ambiguities=["path and content both required for append_file"],
                    suggested_questions=["What content should be appended to the file?"],
                )
            assert path is not None
            return await _append_file(path, content, encoding, create_parents, ensure_newline)
        elif operation == "touch_file":
            assert path is not None  # narrowed by the not-path guard above
            return await _touch_file(path, create_parents)
        elif operation == "compress":
            assert path is not None  # narrowed by the not-path guard above
            return await _compress_path(path, destination_path, archive_format, overwrite)
        elif operation == "decompress":
            assert path is not None  # narrowed by the not-path guard above
            return await _decompress_archive(path, destination_path, overwrite)
        else:
            return _error_response(f"Unknown operation: {operation}", "unsupported_operation")
    except Exception as e:
        logger.error(f"File operation '{operation}' failed: {e}", exc_info=True)
        return _error_response(str(e), "internal_error")


async def _read_file(file_path: str, encoding: str) -> dict[str, Any]:
    """Read file contents with enhanced metadata and suggestions."""
    start_time = time.time()
    try:
        path_obj = _safe_resolve_path(file_path)
        if not path_obj.exists():
            return _error_response(
                f"File does not exist: {file_path}",
                "file_not_found",
                ["Check if the file path is correct", "Verify file permissions"],
            )
        if not path_obj.is_file():
            return _error_response(
                f"Path is not a file: {file_path}",
                "not_a_file",
                [
                    "Use fileops:dir_ops with operation='list_directory' to list directory contents",
                    "Use fileops:dir_ops with operation='directory_tree' for a recursive view",
                    "Check the path and try again",
                ],
            )

        content = path_obj.read_text(encoding=encoding)
        execution_time_ms = int((time.time() - start_time) * 1000)

        # Analyze content for suggestions and quality metrics
        lines = content.splitlines()
        file_size_mb = len(content) / (1024 * 1024)

        recommendations = []
        quality_metrics = {
            "line_count": len(lines),
            "file_size_mb": round(file_size_mb, 2),
            "encoding_detected": encoding,
            "content_type": "text",
        }

        if len(lines) > 1000:
            recommendations.append(
                "File is quite large - consider using read_file_lines with offset/limit for better performance"
            )
        if file_size_mb > 10:
            recommendations.append("Large file detected - consider processing in chunks or using head_file/tail_file")
            quality_metrics["large_file"] = True

        # Detect file type for additional suggestions
        file_extension = path_obj.suffix.lower()
        if file_extension in [".json", ".yaml", ".yml", ".xml"]:
            recommendations.append("Consider using get_file_info for structured data validation")
            quality_metrics["structured_data"] = True
        elif file_extension in [".log", ".txt"]:
            recommendations.append("Consider using grep_file for content searching or tail_file for recent entries")
            quality_metrics["log_file"] = True
        elif file_extension in [".py", ".js", ".ts", ".java", ".cpp"]:
            recommendations.append("Code file detected - consider using agentic_file_workflow for advanced operations")
            quality_metrics["code_file"] = True

        next_steps = []
        related_operations = []

        if len(lines) > 100:
            next_steps.append("Use read_file_lines to read specific sections efficiently")
            related_operations.append("read_file_lines")

        if quality_metrics.get("large_file"):
            next_steps.append("Consider using head_file to preview file content")
            related_operations.append("head_file")

        if quality_metrics.get("code_file"):
            related_operations.append("agentic_workflow")

        return _success_response(
            result={
                "path": str(path_obj),
                "content": content,
                "encoding": encoding,
                "size_bytes": len(content),
                "size_human": _format_file_size(len(content)),
                "line_count": len(lines),
                "file_info": {
                    "extension": file_extension,
                    "readable": True,
                    "writable": path_obj.stat().st_mode & 0o200 != 0,
                },
            },
            operation="read_file",
            execution_time_ms=execution_time_ms,
            quality_metrics=quality_metrics,
            recommendations=recommendations,
            next_steps=next_steps,
            related_operations=related_operations,
        )

    except UnicodeDecodeError as e:
        return _error_response(
            f"Cannot decode as {encoding}: {e!s}",
            "encoding_error",
            [
                "Try a different encoding (utf-8, latin-1, cp1252)",
                "Check if file is binary",
            ],
        )
    except Exception as e:
        return _error_response(
            f"Failed to read file: {e!s}",
            "io_error",
            [
                "Check file permissions",
                "Verify the file is not locked by another process",
            ],
        )


async def _write_file(
    file_path: str, content: str, encoding: str, create_parents: bool, no_backup: bool
) -> dict[str, Any]:
    """Write content to file atomically with per-path locking and optional backup.

    LF guarantee: content is LF-normalized and written with ``newline="\\n"``
    (see concurrency._normalize_to_lf) so Windows never emits CRLF.
    """
    import shutil

    from ..concurrency import _normalize_to_lf

    try:
        path_obj = _safe_resolve_path(file_path)

        # Create timestamped backup if file exists and backup not disabled
        backup_path = None
        if path_obj.exists() and path_obj.is_file() and not no_backup:
            import time as _time

            ts = _time.strftime("%Y%m%d_%H%M%S")
            backup_path = path_obj.with_name(path_obj.stem + f"_{ts}" + path_obj.suffix + ".bak")
            await asyncio.to_thread(shutil.copy2, path_obj, backup_path)

        # Atomic write with per-path lock (LF-normalized inside, encoding honored)
        normalized = _normalize_to_lf(content)
        await file_manager.write_file_atomic(
            str(path_obj), normalized, create_parents=create_parents, encoding=encoding
        )

        response = {
            "path": str(path_obj),
            "size": len(normalized),
            "encoding": encoding,
            "atomic": True,
            "concurrency_safe": True,
            "line_endings": "LF",
        }
        if backup_path:
            response["backup_path"] = str(backup_path)

        return _success_response(
            response,
            next_steps=[f"read_file(path='{file_path}')"],
        )
    except Exception as e:
        return _error_response(f"Failed to write file: {e!s}", "io_error")


async def _edit_file(
    file_path: str,
    old_string: str | None,
    new_string: str | None,
    encoding: str = "utf-8",
    no_backup: bool = False,
    allow_multiple: bool = False,
    is_regex: bool = False,
    ignore_whitespace: bool = False,
    replacements: list[dict] | None = None,
) -> dict[str, Any]:
    """Edit file by replacing text - concurrency-safe with per-path lock, backup, and verification.

    LF guarantee: file content and all replacement strings are LF-normalized;
    the write uses ``newline="\\n"`` so Windows never emits CRLF.
    """
    import re
    import shutil
    import time as _time

    from ..concurrency import FileOperationError, _normalize_to_lf

    try:
        path_obj = _safe_resolve_path(file_path)
        if not path_obj.exists() or not path_obj.is_file():
            return _error_response(f"File not found: {file_path}", "not_found")

        # Build list of edits to apply (LF-normalized so CRLF callers still match LF files)
        edits = []
        if replacements:
            for r in replacements:
                if "old_string" in r and "new_string" in r:
                    edits.append((_normalize_to_lf(r["old_string"]), _normalize_to_lf(r["new_string"])))
        elif old_string is not None and new_string is not None:
            edits.append((_normalize_to_lf(old_string), _normalize_to_lf(new_string)))

        if not edits:
            return _error_response("No replacement specifications provided", "invalid_arguments")

        # Acquire the per-path lock for the entire read→modify→write cycle
        lock = await file_manager._get_file_lock(str(path_obj))
        async with lock:
            try:
                content = path_obj.read_text(encoding=encoding)
            except UnicodeDecodeError:
                return _error_response(
                    f"Cannot read file with encoding '{encoding}'. Try a different encoding.",
                    "encoding_error",
                    ["Try encoding='utf-8-sig' for BOM files", "Try encoding='latin-1' for legacy files"],
                )

            current_content = _normalize_to_lf(content)
            total_occurrences = 0

            for tgt, repl in edits:
                search_pattern = tgt
                if ignore_whitespace and not is_regex:
                    escaped = re.escape(tgt)
                    search_pattern = re.sub(r"\\ [ \t]*", r"\\s+", escaped)
                    is_regex_for_this = True
                else:
                    is_regex_for_this = is_regex

                if is_regex_for_this:
                    count = len(re.findall(search_pattern, current_content))
                    if count == 0:
                        return _error_response(f"Regex pattern '{search_pattern}' not found", "content_not_found")
                    sub_limit = 0 if allow_multiple else 1
                    new_content = re.sub(search_pattern, repl, current_content, count=sub_limit)
                    actual_replaced = count if allow_multiple else 1
                else:
                    count = current_content.count(tgt)
                    if count == 0:
                        return _error_response(f"Text '{tgt}' not found", "content_not_found")
                    sub_limit = -1 if allow_multiple else 1
                    new_content = current_content.replace(tgt, repl, sub_limit)
                    actual_replaced = count if allow_multiple else 1

                current_content = new_content
                total_occurrences += actual_replaced

            # Timestamped backup before write
            backup_path = None
            if not no_backup:
                ts = _time.strftime("%Y%m%d_%H%M%S")
                backup_path = path_obj.with_name(path_obj.stem + f"_{ts}" + path_obj.suffix + ".bak")
                shutil.copy2(path_obj, backup_path)

            # Atomic write - lock already held, use internal helper directly (LF, encoding honored)
            await file_manager._write_atomic_unlocked(
                str(path_obj), current_content, create_parents=False, encoding=encoding
            )

            # Post-write verification
            try:
                verified_content = path_obj.read_text(encoding=encoding)
                verification_ok = len(verified_content) == len(current_content)
            except Exception:
                verification_ok = False

            if not verification_ok:
                if backup_path and backup_path.exists():
                    await asyncio.to_thread(shutil.copy2, backup_path, path_obj)
                    return _error_response("Verification failed - original file restored", "verification_failed")
                return _error_response("Verification failed and no backup available", "verification_failed")

        result = {
            "path": str(path_obj),
            "total_occurrences_replaced": total_occurrences,
            "old_length": len(content),
            "new_length": len(current_content),
            "encoding": encoding,
            "verification": "passed",
            "concurrency_safe": True,
        }
        if backup_path:
            result["backup_path"] = str(backup_path)

        return _success_response(result)

    except FileOperationError as e:
        return _error_response(f"Concurrency/file error: {e}", "io_error")
    except Exception as e:
        return _error_response(f"Failed to edit file: {e!s}", "io_error")


async def _undo_edit(file_path: str) -> dict[str, Any]:
    """Revert to the most recent .bak file matching the base filename."""
    import shutil
    from datetime import datetime

    try:
        path_obj = _safe_resolve_path(file_path)
        parent = path_obj.parent

        # Find all .bak files for this target
        pattern = f"{path_obj.stem}_*{path_obj.suffix}.bak"
        backups = sorted(parent.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)

        if not backups:
            return _error_response(f"No backups found for {file_path}", "no_backups")

        latest_backup = backups[0]
        await asyncio.to_thread(shutil.copy2, latest_backup, path_obj)

        return _success_response(
            {
                "restored_from": str(latest_backup),
                "path": str(path_obj),
                "backup_timestamp": datetime.fromtimestamp(latest_backup.stat().st_mtime).isoformat(),
            },
            "undo_edit",
        )

    except Exception as e:
        return _error_response(f"Undo failed: {e!s}", "undo_error")


async def _delete_file(file_path: str) -> dict[str, Any]:
    """Permanently delete a file."""
    start_time = time.time()
    try:
        path_obj = _safe_resolve_path(file_path)
        if not path_obj.exists():
            return _error_response(
                f"File does not exist: {file_path}",
                "file_not_found",
                [
                    "Check if the file path is correct",
                    "File may have already been deleted",
                ],
            )
        if not path_obj.is_file():
            return _error_response(
                f"Path is not a file: {file_path}",
                "not_a_file",
                ["Use fileops:dir_ops with operation='remove_directory' to delete directories"],
            )
        file_size = path_obj.stat().st_size
        file_name = path_obj.name
        path_obj.unlink()
        elapsed = time.time() - start_time
        return _success_response(
            {
                "deleted": str(path_obj),
                "file_name": file_name,
                "size_bytes": file_size,
                "size_human": _format_file_size(file_size),
                "elapsed_ms": round(elapsed * 1000, 2),
            },
            f"Deleted {file_name} ({_format_file_size(file_size)})",
        )
    except PermissionError as e:
        return _error_response(
            str(e),
            "permission_denied",
            ["Check file permissions", "File may be locked by another process"],
        )
    except Exception as e:
        logger.error(f"delete_file failed: {e}", exc_info=True)
        return _error_response(str(e), "internal_error")


async def _move_file(source_path: str, destination_path: str, overwrite: bool) -> dict[str, Any]:
    """Move file atomically with per-path locking."""
    try:
        source = _safe_resolve_path(source_path)
        dest = _safe_resolve_path(destination_path)
        if not source.exists():
            return _error_response(f"Source does not exist: {source_path}", "not_found")
        if dest.exists() and not overwrite:
            return _error_response(f"Destination exists: {destination_path}", "already_exists")
        result = await file_manager.move_file_safe(str(source), str(dest), create_parents=True)
        return _success_response(result)
    except Exception as e:
        return _error_response(f"Failed to move: {e!s}", "io_error")


async def _copy_file(source_path: str, destination_path: str, overwrite: bool, create_parents: bool) -> dict[str, Any]:
    """Copy file atomically with per-path locking."""
    try:
        source = _safe_resolve_path(source_path)
        dest = _safe_resolve_path(destination_path)
        if not source.exists():
            return _error_response(f"Source does not exist: {source_path}", "not_found")
        if dest.exists() and not overwrite:
            return _error_response(f"Destination exists: {destination_path}", "already_exists")
        result = await file_manager.copy_file_safe(str(source), str(dest), create_parents=create_parents)
        return _success_response(result)
    except Exception as e:
        return _error_response(f"Failed to copy: {e!s}", "io_error")


async def _read_file_lines(file_path: str, offset: int, limit: int | None, encoding: str) -> dict[str, Any]:
    """Read specific lines from file."""
    try:
        path_obj = _safe_resolve_path(file_path)
        if not path_obj.exists() or not path_obj.is_file():
            return _error_response(f"Invalid file path: {file_path}", "not_found")
        content = path_obj.read_text(encoding=encoding)
        lines = content.splitlines(keepends=True)

        if offset >= len(lines):
            selected_lines = []
            end = offset
        else:
            end = len(lines) if limit is None else min(offset + limit, len(lines))
            selected_lines = lines[offset:end]

        return _success_response(
            {
                "content": "".join(selected_lines),
                "offset": offset,
                "limit": limit,
                "first_line_number": (offset + 1) if selected_lines else None,
                "lines_returned": len(selected_lines),
                "total_lines": len(lines),
            },
            next_steps=[f"read_file_lines(path='{file_path}', offset={end}, limit={limit})"]
            if end < len(lines)
            else [],
        )
    except Exception as e:
        return _error_response(f"Failed to read lines: {e!s}", "io_error")


async def _read_multiple_files(file_paths: list[str], encoding: str, max_file_size_mb: float) -> dict[str, Any]:
    """Read multiple files with size protection."""
    try:
        results = {}
        success_count = 0
        skipped_count = 0
        max_file_size_bytes = int(max_file_size_mb * 1024 * 1024)

        for file_path in file_paths:
            try:
                path_obj = _safe_resolve_path(file_path)
                if path_obj.exists() and path_obj.is_file():
                    file_size = path_obj.stat().st_size
                    if file_size > max_file_size_bytes:
                        results[file_path] = {
                            "success": False,
                            "error": f"File too large: {_format_file_size(file_size)} (max: {max_file_size_mb}MB)",
                        }
                        skipped_count += 1
                    else:
                        results[file_path] = {
                            "success": True,
                            "content": path_obj.read_text(encoding=encoding),
                            "size": file_size,
                        }
                        success_count += 1
                else:
                    results[file_path] = {"success": False, "error": "File not found"}
            except Exception as e:
                results[file_path] = {"success": False, "error": str(e)}

        return _success_response(
            {
                "results": results,
                "total_files": len(file_paths),
                "successful_reads": success_count,
                "skipped_large_files": skipped_count,
                "max_file_size_mb": max_file_size_mb,
            },
            related_operations=["read_file", "get_file_info"],
        )
    except Exception as e:
        return _error_response(f"Failed to read multiple files: {e!s}", "io_error")


async def _file_exists(file_path: str, check_type: str, follow_symlinks: bool) -> dict[str, Any]:
    """Check if file/directory exists."""
    try:
        path_obj = _safe_resolve_path(file_path)
        exists = path_obj.exists()
        if not exists:
            return _success_response({"exists": False, "path": str(path_obj)})

        is_file = path_obj.is_file()
        is_dir = path_obj.is_dir()
        type_matches = (
            (check_type == "any") or (check_type == "file" and is_file) or (check_type == "directory" and is_dir)
        )

        return _success_response(
            {
                "exists": True,
                "path": str(path_obj),
                "is_file": is_file,
                "is_dir": is_dir,
                "type_matches": type_matches,
                "check_type": check_type,
            },
            next_steps=[f"read_file(path='{file_path}')"] if is_file else [],
        )
    except Exception as e:
        return _error_response(f"Failed to check existence: {e!s}", "io_error")


async def _get_file_info(
    file_path: str, follow_symlinks: bool, include_content: bool, max_content_size: int
) -> dict[str, Any]:
    """Get detailed file information."""
    try:
        path_obj = _safe_resolve_path(file_path)
        if not path_obj.exists():
            return _error_response(f"Path does not exist: {file_path}", "not_found")

        stat = path_obj.stat(follow_symlinks=follow_symlinks)
        info = {
            "path": str(path_obj),
            "name": path_obj.name,
            "size": stat.st_size,
            "modified": stat.st_mtime,
            "created": stat.st_ctime,
            "accessed": stat.st_atime,
            "permissions": oct(stat.st_mode)[-3:],
            "is_file": path_obj.is_file(),
            "is_dir": path_obj.is_dir(),
            "is_symlink": path_obj.is_symlink(),
            "human_size": _format_file_size(stat.st_size),
        }

        if include_content and path_obj.is_file() and stat.st_size <= max_content_size:
            try:
                info["content"] = path_obj.read_text(encoding="utf-8", errors="ignore")
                info["content_included"] = True
            except Exception:
                info["content_included"] = False
        else:
            info["content_included"] = False

        return _success_response(info, related_operations=["head_file", "read_file"])
    except Exception as e:
        return _error_response(f"Failed to get file info: {e!s}", "io_error")


async def _head_file(file_path: str, lines: int, encoding: str) -> dict[str, Any]:
    """Read first N lines of file."""
    try:
        path_obj = _safe_resolve_path(file_path)
        if not path_obj.exists():
            return _error_response(f"File does not exist: {file_path}", "not_found")
        if not path_obj.is_file():
            return _error_response(
                f"Path is not a file: {file_path}",
                "not_a_file",
                [
                    "Use fileops:dir_ops with operation='list_directory' to list directory contents",
                    "Use fileops:dir_ops with operation='directory_tree' for a recursive view",
                ],
            )

        head_lines: list[str] = []
        truncated = False
        # Stream line-by-line: never load the whole file for a head, and never
        # let one bad byte elsewhere in the file kill the read (errors="replace").
        with path_obj.open("r", encoding=encoding, errors="replace") as fh:
            for line in fh:
                if len(head_lines) >= lines:
                    truncated = True
                    break
                head_lines.append(line)

        return _success_response(
            {
                "content": "".join(head_lines),
                "lines_requested": lines,
                "lines_returned": len(head_lines),
                # Counting total lines would require reading the entire file,
                # which defeats the point of head. None = not counted.
                "total_lines": None if truncated else len(head_lines),
                "encoding": encoding,
                "path": str(path_obj),
            },
            next_steps=[f"read_file_lines(path='{file_path}', offset={lines})"] if truncated else [],
        )
    except Exception as e:
        return _error_response(f"Failed to read head: {e!s}", "io_error")


async def _tail_file(file_path: str, lines: int, encoding: str) -> dict[str, Any]:
    """Read last N lines of file."""
    try:
        path_obj = _safe_resolve_path(file_path)
        if not path_obj.exists():
            return _error_response(f"File does not exist: {file_path}", "not_found")
        if not path_obj.is_file():
            return _error_response(
                f"Path is not a file: {file_path}",
                "not_a_file",
                [
                    "Use fileops:dir_ops with operation='list_directory' to list directory contents",
                    "Use fileops:dir_ops with operation='directory_tree' for a recursive view",
                ],
            )

        # Read backwards from EOF in blocks: O(tail size), not O(file size).
        # A 10MB log with one bad byte at position 500k must not kill a
        # 10-line tail - decode the tail bytes only, with errors="replace".
        if lines <= 0:
            selected_text, returned = "", 0
        else:
            block_size = 8192
            with path_obj.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                pos = fh.tell()
                buf = b""
                # lines + 1 newlines guarantee at least `lines` complete lines
                # after the (possibly partial) first line in the buffer.
                while pos > 0 and buf.count(b"\n") <= lines:
                    step = min(block_size, pos)
                    pos -= step
                    fh.seek(pos)
                    buf = fh.read(step) + buf
            text = buf.decode(encoding, errors="replace")
            tail_lines = text.splitlines(keepends=True)[-lines:]
            selected_text, returned = "".join(tail_lines), len(tail_lines)

        return _success_response(
            {
                "content": selected_text,
                "lines_requested": lines,
                "lines_returned": returned,
                # Counting total lines would require reading the whole file,
                # which defeats the point of tail. None = not counted.
                "total_lines": None,
                "encoding": encoding,
                "path": str(path_obj),
            }
        )
    except Exception as e:
        return _error_response(f"Failed to read tail: {e!s}", "io_error")


async def _get_file_hash(file_path: str, algorithm: str) -> dict[str, Any]:
    """Hash a file in streaming chunks (never loads whole file)."""
    import hashlib

    try:
        path_obj = _safe_resolve_path(file_path)
        if not path_obj.exists() or not path_obj.is_file():
            return _error_response(f"Invalid file path: {file_path}", "not_found")
        algo = algorithm.lower()
        if algo not in ("md5", "sha1", "sha256"):
            return _error_response(
                f"Unsupported hash algorithm: {algorithm}",
                "invalid_arguments",
                ["Use md5, sha1, or sha256"],
            )
        hasher = hashlib.new(algo)
        size = 0
        with path_obj.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                hasher.update(chunk)
                size += len(chunk)
        return _success_response(
            {
                "path": str(path_obj),
                "algorithm": algo,
                "hash": hasher.hexdigest(),
                "size_bytes": size,
                "size_human": _format_file_size(size),
            }
        )
    except Exception as e:
        return _error_response(f"Failed to hash file: {e!s}", "io_error")


async def _append_file(
    file_path: str, content: str, encoding: str, create_parents: bool, ensure_newline: bool
) -> dict[str, Any]:
    """Append content with per-path lock (log-safe, no read-modify-write).

    LF guarantee: appended content is LF-normalized and the file is opened
    with ``newline="\\n"`` so Windows never emits CRLF.
    """
    from ..concurrency import _normalize_to_lf

    try:
        path_obj = _safe_resolve_path(file_path)
        lock = await file_manager._get_file_lock(str(path_obj))
        normalized = _normalize_to_lf(content)
        async with lock:
            if create_parents:
                path_obj.parent.mkdir(parents=True, exist_ok=True)
            prefix = ""
            if ensure_newline and path_obj.exists() and path_obj.stat().st_size > 0:
                with path_obj.open("rb") as fh:
                    fh.seek(-1, os.SEEK_END)
                    last = fh.read(1)
                if last not in (b"\n", b"\r"):
                    prefix = "\n"
            with path_obj.open("a", encoding=encoding, errors="replace", newline="\n") as fh:
                fh.write(prefix + normalized)
        stat = path_obj.stat()
        return _success_response(
            {
                "path": str(path_obj),
                "appended_bytes": len((prefix + normalized).encode(encoding, errors="replace")),
                "size_bytes": stat.st_size,
                "size_human": _format_file_size(stat.st_size),
                "atomic": False,
                "locked": True,
                "line_endings": "LF",
            }
        )
    except Exception as e:
        return _error_response(f"Failed to append: {e!s}", "io_error")


async def _touch_file(file_path: str, create_parents: bool) -> dict[str, Any]:
    """Create empty file if missing, otherwise update mtime (like touch)."""
    try:
        path_obj = _safe_resolve_path(file_path)
        if create_parents:
            path_obj.parent.mkdir(parents=True, exist_ok=True)
        existed = path_obj.exists()
        path_obj.touch(exist_ok=True)
        stat = path_obj.stat()
        return _success_response(
            {
                "path": str(path_obj),
                "created": not existed,
                "size_bytes": stat.st_size,
                "modified": stat.st_mtime,
            }
        )
    except Exception as e:
        return _error_response(f"Failed to touch file: {e!s}", "io_error")


_ARCHIVE_EXT = {"zip": ".zip", "tar": ".tar", "gztar": ".tar.gz"}


async def _compress_path(target: str, destination: str | None, archive_format: str, overwrite: bool) -> dict[str, Any]:
    """Compress a file or directory with the stdlib (zip/tar/gztar). No shell."""
    import shutil
    import zipfile

    try:
        src = _safe_resolve_path(target)
        if not src.exists():
            return _error_response(f"Path does not exist: {target}", "not_found")
        fmt = (archive_format or "zip").lower()
        if fmt not in _ARCHIVE_EXT:
            return _error_response(
                f"Unsupported archive format: {archive_format}",
                "invalid_arguments",
                ["Use zip, tar, or gztar"],
            )
        if destination:
            dst = _safe_resolve_path(destination)
            if dst.exists() and not overwrite:
                return _error_response(
                    f"Destination exists: {dst}",
                    "already_exists",
                    ["Re-run with overwrite=True"],
                )
            if dst.suffix.lower() in (".zip", ".tar", ".gz"):
                base = str(dst.with_suffix("").with_suffix("") if fmt == "gztar" else dst.with_suffix(""))
                out_dir = dst.parent
            else:
                base = str(dst)
                out_dir = dst.parent
            out_dir.mkdir(parents=True, exist_ok=True)
        else:
            base = str(src.parent / (src.name + "_archive"))
            if src.is_file():
                base = str(src.parent / src.stem)
        if src.is_file() and fmt == "zip":

            def _zip_single() -> str:
                archive = base + ".zip"
                if Path(archive).exists():
                    if not overwrite:
                        raise FileExistsError(archive)
                    Path(archive).unlink()
                with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
                    zf.write(src, arcname=src.name)
                return archive

            try:
                archive = await asyncio.to_thread(_zip_single)
            except FileExistsError as e:
                return _error_response(
                    f"Destination exists: {e}",
                    "already_exists",
                    ["Re-run with overwrite=True"],
                )
        else:

            def _make() -> str:
                return shutil.make_archive(base, fmt, root_dir=str(src.parent), base_dir=src.name)

            if Path(base + _ARCHIVE_EXT[fmt]).exists() and not overwrite:
                return _error_response(
                    f"Destination exists: {base + _ARCHIVE_EXT[fmt]}",
                    "already_exists",
                    ["Re-run with overwrite=True"],
                )
            archive = await asyncio.to_thread(_make)
        stat = Path(archive).stat()
        return _success_response(
            {
                "source": str(src),
                "archive": str(archive),
                "format": fmt,
                "size_bytes": stat.st_size,
                "size_human": _format_file_size(stat.st_size),
            }
        )
    except Exception as e:
        return _error_response(f"Failed to compress: {e!s}", "io_error")


async def _decompress_archive(target: str, destination: str | None, overwrite: bool) -> dict[str, Any]:
    """Extract a zip/tar archive with the stdlib. Never overwrites without the flag."""
    import shutil

    try:
        src = _safe_resolve_path(target)
        if not src.exists() or not src.is_file():
            return _error_response(f"Invalid archive path: {target}", "not_found")
        if destination:
            out_dir = _safe_resolve_path(destination)
        else:
            out_dir = src.parent / src.stem
        if out_dir.exists() and any(out_dir.iterdir()) and not overwrite:
            return _error_response(
                f"Destination is not empty: {out_dir}",
                "already_exists",
                ["Re-run with overwrite=True or pick an empty directory"],
            )
        out_dir.mkdir(parents=True, exist_ok=True)

        def _unpack() -> None:
            shutil.unpack_archive(str(src), str(out_dir))

        await asyncio.to_thread(_unpack)
        count = sum(1 for _ in out_dir.rglob("*") if _.is_file())
        return _success_response({"archive": str(src), "destination": str(out_dir), "file_count": count})
    except shutil.ReadError as e:
        return _error_response(
            f"Unsupported or corrupt archive: {e!s}",
            "invalid_archive",
            ["Use a zip, tar, or tar.gz file"],
        )
    except Exception as e:
        return _error_response(f"Failed to decompress: {e!s}", "io_error")
