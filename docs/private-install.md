# Install from a private repository

The Marketplace only installs public repositories; for HomeCMDB itself, use the Marketplace as described in the [README](../README.md#installation). This page is for a private copy (set `HOMECMDB_REPO=owner/name` for your own). Use `install.sh` from the Terminal / SSH app in Home Assistant instead. You need a fine-grained GitHub token with read-only access to *Contents* of this repository.

```bash
read -rsp "GitHub token: " T && echo && curl -fsSL -H "Authorization: Bearer $T" -H "Accept: application/vnd.github.raw" https://api.github.com/repos/hugomeeuwes/homecmdb/contents/install.sh | HOMECMDB_TOKEN="$T" bash
```

The script installs the latest release (or `main` when there is none) into `custom_components/homecmdb`, keeps the previous version in `.homecmdb/previous`, stores the token in `.homecmdb/token` (mode 600) and offers to restart Home Assistant. To update, run `bash /config/.homecmdb/install.sh`. Set `HOMECMDB_REF` to install a specific branch or tag.

Note: `.homecmdb/token` is part of Home Assistant backups. Revoke the token on GitHub if a backup leaks.

To switch to the Marketplace later, install HomeCMDB there and stop using the script. Your data is not in `custom_components`, so it stays. Then delete `/config/.homecmdb` and revoke the token.
