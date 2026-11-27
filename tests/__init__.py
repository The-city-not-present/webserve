"""Tests for webserve, run both standalone and embedded.

This ``tests`` directory is a package (has this ``__init__.py``) so that pytest
imports the test modules under a fully-qualified name (``webserve.tests.*`` when
webserve is checked out on its own, or
``<parent>.webserver_engine.webserve.tests.*`` when it is embedded as a
submodule).  The test modules therefore use relative imports
(``from ..src.webserver import ...``) and always reach webserve's own ``src``
package, never a same-named ``src`` package that a parent project may also
define on ``sys.path``.
"""
