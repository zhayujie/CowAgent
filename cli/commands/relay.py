"""cow relay - Run the meeting point for devices that cannot reach each other.

Goes on a machine with a public address. A CowAgent behind NAT connects out to
it (``relay_url`` and ``relay_key`` in its config.json), and its paired devices
reach it there from any network.
"""

import asyncio
import logging
import secrets
import ssl
import sys

import click

from cli.utils import get_cli_language


@click.command()
@click.option("--host", default="0.0.0.0", show_default=True, help="Address to listen on")
@click.option("--port", default=9890, show_default=True, type=click.IntRange(1, 65535), help="Port to listen on")
@click.option("--key", envvar="COW_RELAY_KEY", default="",
              help="Key instances connect with; better passed as COW_RELAY_KEY")
@click.option("--certfile", type=click.Path(exists=True, dir_okay=False), help="PEM certificate chain, to serve HTTPS")
@click.option("--keyfile", type=click.Path(exists=True, dir_okay=False), help="PEM private key of the certificate")
@click.option("--behind-proxy", is_flag=True,
              help="Only a reverse proxy can reach this port; take device addresses from its headers")
def relay(host, port, key, certfile, keyfile, behind_proxy):
    """Run a relay that connects devices across networks."""
    get_cli_language()
    from common import i18n
    from common.relay import server
    _t = i18n.t

    key = key.strip()
    if len(key) < server.MIN_KEY_LENGTH:
        click.echo(click.style(_t(
            f"需要至少 {server.MIN_KEY_LENGTH} 个字符的密钥，通过环境变量 COW_RELAY_KEY 设置。可以使用这个新生成的：",
            f"A key of at least {server.MIN_KEY_LENGTH} characters is needed, set as COW_RELAY_KEY. "
            "Here is a new one you can use:"), fg="red"), err=True)
        click.echo(f"  COW_RELAY_KEY={secrets.token_urlsafe(32)}", err=True)
        sys.exit(1)
    if bool(certfile) != bool(keyfile):
        raise click.UsageError("--certfile and --keyfile go together")

    context = None
    if certfile:
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        try:
            context.load_cert_chain(certfile, keyfile)
        except (OSError, ssl.SSLError) as e:
            raise click.ClickException(f"Could not load the certificate: {e}") from e
    elif not behind_proxy:
        click.echo(click.style(_t(
            "未启用 HTTPS：只应在内网使用。公网请指定 --certfile 和 --keyfile，"
            "或放在提供 HTTPS 的反向代理后面并加上 --behind-proxy。",
            "Serving plain HTTP, which is only fit for a private network. On the internet, pass --certfile "
            "and --keyfile, or put it behind a reverse proxy with HTTPS and add --behind-proxy."),
            fg="yellow"), err=True)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        asyncio.run(server.serve(host, port, key, context, behind_proxy))
    except KeyboardInterrupt:
        pass
    except OSError as e:
        raise click.ClickException(f"Could not listen on {host}:{port}: {e}") from e
