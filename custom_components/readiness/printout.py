"""Printouts served by Home Assistant, so a phone can open them in its own browser.

The Home Assistant apps can't print or download from inside the panel. The
panel sends the printout here and gets back a signed link that works for ten
minutes; the phone's browser opens it and can print, save as PDF or share it.
Printouts are kept in memory only and dropped once they expire.
"""

from __future__ import annotations

import secrets
import time
from datetime import timedelta
from typing import Any

import voluptuous as vol
from aiohttp import web

from homeassistant.components import websocket_api
from homeassistant.components.http import HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.http import KEY_HASS

from .const import DOMAIN

KEY = f"{DOMAIN}_printouts"
TTL = timedelta(minutes=10)
MAX_BYTES = 2_000_000
MAX_KEPT = 20


def _store(hass: HomeAssistant) -> dict[str, tuple[str, float]]:
    store: dict[str, tuple[str, float]] = hass.data.setdefault(KEY, {})
    now = time.monotonic()
    for token in [t for t, (_, exp) in store.items() if exp < now]:
        store.pop(token)
    while len(store) >= MAX_KEPT:
        store.pop(next(iter(store)))
    return store


@callback
def async_register(hass: HomeAssistant) -> None:
    hass.http.register_view(ReadinessPrintoutView())
    websocket_api.async_register_command(hass, ws_printout)


@websocket_api.websocket_command(
    {vol.Required("type"): "readiness/printout", vol.Required("html"): vol.All(str, vol.Length(max=MAX_BYTES))}
)
@callback
def ws_printout(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    token = secrets.token_urlsafe(24)
    _store(hass)[token] = (msg["html"], time.monotonic() + TTL.total_seconds())
    url = async_sign_path(hass, f"/api/{DOMAIN}/printout/{token}", TTL, refresh_token_id=connection.refresh_token_id)
    connection.send_result(msg["id"], {"url": url})


# A toolbar on the served page (never printed): the app may open the link inside itself, with no browser buttons
TOOLBAR = """<style>
.rd-bar{position:sticky;top:0;z-index:9;display:flex;gap:10px;flex-wrap:wrap;align-items:center;
padding:calc(env(safe-area-inset-top,0px) + 10px) 14px 10px;margin:-24px -24px 16px;
background:#1c1c1f;color:#e3e3e6;font:400 15px/1.2 Roboto,system-ui,-apple-system,sans-serif}
.rd-bar .t{flex-basis:100%;font-size:16px;font-weight:500;margin-bottom:2px}
.rd-bar button,.rd-bar a{padding:9px 16px;border:1px solid #5d5e66;border-radius:20px;background:transparent;color:#e3e3e6;
font:inherit;text-decoration:none;cursor:pointer}
.rd-bar .main{background:#b4c5ff;border-color:#b4c5ff;color:#1c2b5c;font-weight:500}
@media screen and (max-width:600px){.rd-bar{margin:-14px -14px 14px}}
@media print{.rd-bar{display:none}}
</style>
<div class="rd-bar" id="rd-bar">
<div class="t" id="rd-t"></div>
<button type="button" onclick="history.length>1?history.back():location.assign('/readiness')">Back</button>
<button type="button" id="rd-share" hidden>Share</button>
<a id="rd-chrome" hidden>Open in browser</a>
<button type="button" class="main" onclick="window.print()">Print / PDF</button>
</div>
<script>
(function(){
  document.getElementById('rd-t').textContent=document.title;
  var share=document.getElementById('rd-share');
  if(navigator.share){share.hidden=false;share.onclick=function(){navigator.share({title:document.title,url:location.href}).catch(function(){});};}
  if(/Android/i.test(navigator.userAgent)&&/Home ?Assistant/i.test(navigator.userAgent)){
    var a=document.getElementById('rd-chrome');a.hidden=false;
    a.href='intent://'+location.host+location.pathname+location.search+'#Intent;scheme='+location.protocol.replace(':','')+';action=android.intent.action.VIEW;end';
  }
})();
</script>"""


def _with_toolbar(html: str) -> str:
    at = html.find("<body>")
    return html[: at + 6] + TOOLBAR + html[at + 6 :] if at >= 0 else TOOLBAR + html


class ReadinessPrintoutView(HomeAssistantView):
    url = f"/api/{DOMAIN}/printout/{{token}}"
    name = f"api:{DOMAIN}:printout"
    requires_auth = True  # satisfied by the signed link

    async def get(self, request: web.Request, token: str) -> web.Response:
        entry = _store(request.app[KEY_HASS]).get(token)
        if entry is None:
            return web.Response(status=404, text="This printout has expired. Open it again from the Readiness panel.")
        return web.Response(text=_with_toolbar(entry[0]), content_type="text/html", charset="utf-8",
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
