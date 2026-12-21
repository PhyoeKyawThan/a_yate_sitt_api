from pathlib import Path

from django.conf import settings
from django.core.wsgi import get_wsgi_application
from whitenoise import WhiteNoise

application = WhiteNoise(get_wsgi_application())
if not settings.CLIENT_DEMO:
    raise RuntimeError("Use config.render_demo for this application.")
root = Path(settings.FRONTEND_DIST_ROOT)
# Expose only the exported asset trees. HTML must pass the demo access check.
application.add_file_to_dictionary("/favicon.ico", str(root / "favicon.ico"))
for directory in ("assets", "_expo"):
    application.add_files(root / directory, prefix=f"/{directory}/")
