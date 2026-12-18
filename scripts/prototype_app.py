"""The API and the built website as one server. Used only by `scripts.prototype`."""
from fastapi import HTTPException
from fastapi.responses import FileResponse

from app.main import app
from scripts.prototype import SITE

# The API's own greeting gives way to the website's front page.
app.router.routes = [route for route in app.router.routes
                     if getattr(route, "path", None) != "/"]


@app.get("/{path:path}", include_in_schema=False)
def website(path: str) -> FileResponse:
    if path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Not Found")
    wanted = (SITE / path).resolve()
    if path and wanted.is_relative_to(SITE) and wanted.is_file():
        return FileResponse(wanted)
    # Any other address is a page: the browser's own router decides which.
    return FileResponse(SITE / "index.html", headers={"Cache-Control": "no-cache"})
