"""Patches on server that hold only while one test module runs. unittest imports every test module before it runs any,
so patches made at import all land at once and the last module's win: another module's tests then meet the wrong tmux
server or ssh (and the guards stop them)."""

def pinned(server, pins, after=None):
    """setUpModule and tearDownModule that set `pins` on server, then put the old values back (after running `after`)."""
    saved = {}
    def setUpModule():
        saved.update({k: getattr(server, k) for k in pins})
        for k, v in pins.items(): setattr(server, k, v)
    def tearDownModule():
        try:
            if after: after()
        finally:
            for k, v in saved.items(): setattr(server, k, v)
            saved.clear()
    return setUpModule, tearDownModule
