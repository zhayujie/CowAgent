"""Reaching a CowAgent behind NAT through a relay both sides dial out to.

- ``server``: the relay itself, run on a machine with a public address by
  ``cow relay``. It pairs nothing and stores nothing; it passes HTTP requests
  for ``/i/<route>/...`` to the instance connected under that route.
- ``client``: keeps an instance connected to a relay and answers the requests
  that come through it from the instance's own web console.
- ``protocol``: the frames the two exchange over one WebSocket.
"""
