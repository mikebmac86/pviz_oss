# SPDX-License-Identifier: AGPL-3.0-only
# services/download_links.py
from __future__ import annotations

import os
from typing import Final

# Lifetime of presigned artifact download URLs (AP-A02-08), PVIZ_ARTIFACT_URL_TTL_SECONDS,
# 60 s .. 24 h, default 1 hour. The S2 API hands out links on request
# (GET /jobs/{id}/artifact-links) and never stores them; the frontend relaunch fetches them
# on click and can lower this to 900 (15 min).
DOWNLOAD_URL_EXPIRES_SECONDS: Final[int] = min(max(int(os.getenv("PVIZ_ARTIFACT_URL_TTL_SECONDS", "3600")), 60),
                                               86400)
