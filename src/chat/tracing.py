import json

class Tracer:
    """Prints each tool call with the arguments the model chose and what came back."""

    def __init__(self):
        self.enabled = False
        self.file = None
        self.terminal_limit = 1500

    def emit(self, text="", terminal=None):
        print(text if terminal is None else terminal)
        if self.file:
            self.file.write(text + "\n")
            self.file.flush()

    def tool(self, name, args, output):
        """The terminal shortens long outputs; the file keeps them whole."""
        limit = self.terminal_limit
        shown = output if len(output) <= limit else output[:limit] + f" ... (+{len(output) - limit} characters, whole output in the trace file)"
        self.emit(f"\n-> {name}({json.dumps(args)})\n<- {output}", terminal=f"\n-> {name}({json.dumps(args)})\n<- {shown}")


TRACER = Tracer()
