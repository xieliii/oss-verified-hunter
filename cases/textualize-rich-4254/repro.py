import io

from rich.console import Console
from rich.panel import Panel


def test_fitted_panel_keeps_wider_subtitle():
    stream = io.StringIO()
    console = Console(file=stream, width=80, legacy_windows=False)
    console.print(Panel.fit("Hello", title="App", subtitle="press q to quit"))
    assert "press q to quit" in stream.getvalue().splitlines()[-1]
