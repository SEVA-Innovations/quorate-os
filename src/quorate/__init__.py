"""Quorate setup engine: the root half of the Control Center (Cockpit > Quorate).

Installed to /usr/lib/quorate/python/quorate/; the executables in /usr/libexec/quorate/ put that folder on sys.path.
Standard library only (no PyYAML on the target), Python 3.9 or newer.

  quorate.platform   edition, base, arch (blueprint 3.1)
  quorate.hardware   hardware profile (3.6)
  quorate.module     Module, SetupError: what a setup module is (3.2)
  quorate.context    Context: what a module is given (ctx), with a dry-run mode for tests
  quorate.schema     the form a module declares (3.3) and its validation
  quorate.engine     module discovery, ordering, apply/status/schema/action
  quorate.stacks     app stacks (3.5)
  quorate.gateway    host nginx, routes and the internal certificate authority (3.7)
  quorate.identity   the OIDC client registry (3.8)
  quorate.heal       Quorate Heal and /run/quorate/summary.json (3.8a)
  quorate.cli        the quorate-setup command (3.4)
"""

__version__ = "2.0.0"
