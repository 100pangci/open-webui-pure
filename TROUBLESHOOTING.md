# Open WebUI Pure Troubleshooting

Short list of the failures that actually happen with this fork. This is not
the upstream Open WebUI troubleshooting guide: Ollama, RAG, web search, tools
and audio do not exist here.

## The container starts but the model list is empty

1. Check the provider URL from inside the container — `localhost` there is the
   container, not your machine:

   ```bash
   podman exec open-webui sh -c 'curl -fsS "${OPENAI_API_BASE_URL%/}/models" -H "Authorization: Bearer $OPENAI_API_KEY"'
   ```

   This checks the single provider configured through the container environment.
   If connections were saved through the UI, check those entries separately.

2. For a provider running on the host, use `host.containers.internal` or the
   host LAN IP (for example `http://192.168.1.20:8000/v1`), not `127.0.0.1`.
3. Verify `OPENAI_API_BASE_URL` / `OPENAI_API_KEY` (or the connection in
   **Admin Settings → Connections**) and that the URL ends with `/v1` when the
   server expects it.

## The container cannot reach the internet (provider, OAuth, avatars)

Set proxy variables before starting:

```bash
export HTTPS_PROXY=http://host.containers.internal:3128
podman compose up -d --force-recreate
```

- `127.0.0.1` inside the container is the container itself.
- `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` and `NO_PROXY` are forwarded to the
  container by `docker-compose.yml`; nothing is auto-detected.
- Some providers are reachable directly — leave the variables unset if so.

## A feature returns 501 / "not available"

Most optional features are compiled into the image at build time or installed
as extras. Run the Python commands from the root of this checkout so pip
uses the local Pure project. For containers, set the build flag before
rebuilding from source.

| Feature                       | Enable with                                                                |
| ----------------------------- | -------------------------------------------------------------------------- |
| PostgreSQL                    | `WEBUI_ENABLE_POSTGRES=true` or `pip install ".[postgres]"`       |
| Redis                         | `WEBUI_ENABLE_REDIS=true` or `pip install ".[redis]"`             |
| Azure OpenAI / Entra ID token | `WEBUI_ENABLE_AZURE=true` or `pip install ".[azure]"`             |
| LDAP                          | `WEBUI_ENABLE_LDAP=true` or `pip install ".[ldap]"`               |
| Backend PDF export            | `WEBUI_ENABLE_PDF=true` or `pip install ".[pdf]"`                 |
| Admin code formatting         | `WEBUI_ENABLE_CODE_FORMAT=true` or `pip install ".[code-format]"` |
| Pillow image normalization    | `WEBUI_ENABLE_PILLOW=true` or `pip install ".[pillow]"`           |

Rebuild after changing a build arg: `./podman.sh update`.

## Data disappeared after an update

Inspect the existing container before removing it. The Compose key
`open-webui` maps to a volume whose actual name depends on the project.

```bash
podman inspect open-webui --format '{{range .Mounts}}{{println .Name .Source .Destination}}{{end}}'
podman volume ls
```

Locate the entry for `/app/backend/data`. If you moved the checkout or
changed the Compose project name, check which volume was attached before
the update. Keep both volumes until you have verified the data and a
backup. See the [database compatibility guide](docs/db-compat.md) before
restoring a database.

## Sessions are lost after every rebuild

The JWT signing key must live inside the volume. `docker-compose.yml` sets
`WEBUI_SECRET_KEY_FILE=/app/backend/data/.webui_secret_key`; keep that setting
(or set a fixed `WEBUI_SECRET_KEY`) if you write your own compose file.

## The container keeps running the old image after `podman compose build`

This is a compose quirk: an unchanged compose config does not recreate the
container when only the image ID changed. Use:

```bash
./podman.sh update
```

This rebuilds from the local checkout. For a published image, export
`WEBUI_IMAGE`, run `podman pull "$WEBUI_IMAGE"` and then `./podman.sh up`.
The wrapper compares local image IDs before starting.

## SQLite: slow browsing with a very large database

The defaults (16 MiB page cache, 64 MiB mmap) are tuned for personal and small
deployments. The bundled Compose service does not forward these two
variables. Set them in the backend environment or add them to the service’s
`environment` mapping and recreate the container to apply them.

```bash
DATABASE_SQLITE_PRAGMA_CACHE_SIZE=-65536   # KiB (SQLite convention)
DATABASE_SQLITE_PRAGMA_MMAP_SIZE=268435456
```

## Where logs are

```bash
./podman.sh logs                    # container logs
journalctl -t open-webui            # only if you run it under systemd
```

For upstream Open WebUI issues unrelated to this fork, see
<https://github.com/open-webui/open-webui>.
