"""A reload asks for each console asset with the ETag the browser kept, and gets a
304 when the file is unchanged. A reverse proxy that compresses the response
(nginx with gzip on) hands the browser a weak W/"..." copy of that tag, so that
is the form it comes back in, sometimes alongside other tags."""

import pytest
import web

from channel.web.api import pages

ASSET = "js/boot.js"


@pytest.fixture
def app():
    return web.application(("/assets/(.*)", "AssetsHandler"), vars(pages))


def get(app, **headers):
    env = {"HTTP_" + name.upper().replace("-", "_"): value for name, value in headers.items()}
    return app.request("/assets/" + ASSET, env=env)


def test_unchanged_asset_answers_304(app):
    etag = get(app).headers["ETag"]
    assert get(app, **{"If-None-Match": etag}).status.startswith("304")


def test_weak_copy_of_the_etag_still_answers_304(app):
    etag = get(app).headers["ETag"]
    assert get(app, **{"If-None-Match": "W/" + etag}).status.startswith("304")


def test_etag_in_a_list_still_answers_304(app):
    etag = get(app).headers["ETag"]
    response = get(app, **{"If-None-Match": '"stale", ' + etag})
    assert response.status.startswith("304")


def test_other_etag_gets_the_file(app):
    response = get(app, **{"If-None-Match": '"something-else"'})
    assert response.status.startswith("200")
    assert response.data
