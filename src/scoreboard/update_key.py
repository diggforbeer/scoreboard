"""The public half of the key that signs every release's manifest.json (Ed25519, hex).

The private half is the `UPDATE_SIGNING_KEY` GitHub Actions secret (backup on
the maintainer's workstation). The updater refuses any release whose manifest
is not signed by this key, so rotating it means shipping a release signed by
the OLD key that carries the new one.
"""

PUBLIC_KEY_HEX = "30cd247dbfeaf803530f10e6e0da9161150665745a29ec8e1458dd5d704e6131"
