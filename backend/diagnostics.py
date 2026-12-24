from contextvars import ContextVar

# Set only for authenticated simulator requests. Public eval responses never include traces.
trace_context: ContextVar[dict | None] = ContextVar("trace_context", default=None)


def trace(name, value):
    current = trace_context.get()
    if current is not None:
        current[name] = value
