# gcs-workspace-pi

Minimal Pi-harness example that mounts a named GCS storage binding as the whole `/workspace` directory.

First connect storage for the current org:

```bash
dari storage connect gcs workspace \
  --bucket customer-bucket \
  --base-prefix dari/dev \
  --service-account-key ./gcs-key.json
```

Then deploy:

```bash
dari deploy dari-dev-examples/gcs-workspace-pi
```

Each session mounts only its derived prefix:

```text
gs://customer-bucket/dari/dev/sessions/<session_id>/
```
