"""Effects container: the no-op action.

Every MarvAction carries an Action (a container that runs and may have network
side effects). Actions that only display/announce use `noop`, which runs and
does nothing. Marv may short-circuit a recognized `(noop)` to avoid spawning a
container, but it remains a real ACE action for faithfulness.
"""

from ace_py import action, run


@action
def noop() -> None:
    """Do nothing. The neutral Action for display-only MarvActions."""
    pass


if __name__ == "__main__":
    run()
