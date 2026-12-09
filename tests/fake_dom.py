"""Stand-ins for the browser, for testing the PyScript classes in static/py.

Only what those classes touch: elements found by id, created elements, and
the few window objects they call. A test sets what a fetch returns.
"""

from __future__ import annotations

from typing import Any


class FakeElement:
    def __init__(self) -> None:
        self.children: list[FakeElement] = []
        self.attributes: dict[str, str] = {}
        self.listeners: list = []
        self.content = self
        self.textContent = ""
        self.hidden = False
        self.disabled = False
        self.checked = False
        self.value = ""
        self.href = ""

    def appendChild(self, child: FakeElement) -> None:
        self.children.append(child)

    def replaceChildren(self) -> None:
        self.children = []

    def setAttribute(self, name: str, value: str) -> None:
        self.attributes[name] = value

    def getAttribute(self, name: str) -> str | None:
        return self.attributes.get(name)

    def addEventListener(self, _event: str, listener) -> None:
        self.listeners.append(listener)

    def cloneNode(self, _deep: bool) -> FakeElement:
        return FakeElement()

    def scrollIntoView(self) -> None:
        pass

    @property
    def firstElementChild(self) -> FakeElement:
        return FakeElement()


class FakeDocument:
    def __init__(self) -> None:
        self.ids: dict[str, FakeElement] = {}

    def createElement(self, _tag: str) -> FakeElement:
        return FakeElement()

    def getElementById(self, element_id: str) -> FakeElement:
        return self.ids.setdefault(element_id, FakeElement())


class FakeStorage:
    """sessionStorage."""

    def __init__(self, items: dict[str, str] | None = None) -> None:
        self.items = dict(items or {})

    def getItem(self, key: str) -> str | None:
        return self.items.get(key)

    def setItem(self, key: str, value: str) -> None:
        self.items[key] = value

    def removeItem(self, key: str) -> None:
        self.items.pop(key, None)


class FakeResponse:
    def __init__(self, status: int, body: Any = None) -> None:
        self.status = status
        self.ok = 200 <= status < 300
        self.body = body

    async def json(self) -> Any:
        if self.body is None:
            raise ValueError("no JSON body")
        return self.body


class FakeAbortController:
    def __init__(self) -> None:
        self.signal = object()
        self.aborted = False

    def abort(self) -> None:
        self.aborted = True


class _New:
    """A JavaScript class, as Pyodide shows it: ``Class.new(...)``."""

    def __init__(self, make) -> None:
        self.make = make

    def new(self, *args):
        return self.make(*args)


class FakeOptions:
    """A JavaScript object literal."""


class FakeWindow:
    """The browser window. ``responses`` maps a URL to what fetching it returns."""

    def __init__(self, session: dict[str, str] | None = None) -> None:
        self.sessionStorage = FakeStorage(session)
        self.responses: dict[str, FakeResponse] = {}
        self.fetched: list[tuple[str, Any]] = []
        self.controllers: list[FakeAbortController] = []
        # Called with each URL as it's fetched, to look at the page meanwhile.
        self.on_fetch = lambda _url: None
        self.Object = _New(FakeOptions)
        self.FormData = _New(_FormData)
        self.AbortController = _New(self._controller)

    def _controller(self) -> FakeAbortController:
        controller = FakeAbortController()
        self.controllers.append(controller)
        return controller

    async def fetch(self, url: str, options: Any = None) -> FakeResponse:
        self.fetched.append((url, options))
        self.on_fetch(url)
        return self.responses.get(url, FakeResponse(404, {"detail": "Not Found"}))


class _FormData:
    def __init__(self) -> None:
        self.fields: list[tuple[str, Any]] = []

    def append(self, name: str, value: Any) -> None:
        self.fields.append((name, value))


class FakeFiles:
    """An ``<input type="file">``'s FileList."""

    def __init__(self, *names: str) -> None:
        self.names = names
        self.length = len(names)

    def item(self, index: int) -> str:
        return self.names[index]
