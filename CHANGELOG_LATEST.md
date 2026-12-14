# filesystem-mcp v3.1.1

Security patch release.

### Security

- **Path traversal in `file_ops(operation="decompress")` (CVE-2007-4559 class).** `shutil.unpack_archive()` on a tar archive applied no member filter, so a crafted tarball could write outside the destination. Tar formats now unpack with PEP 706 `filter="data"`; zip is unchanged (zipfile already sanitises names). Regression tests in `tests/unit/test_decompress_containment.py`.

Upgrade recommended for anyone who unpacks archives from untrusted sources through this server.
