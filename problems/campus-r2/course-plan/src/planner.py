from pool import requirements


class Planner:
    def __init__(self, rows):
        self.graph = requirements(rows)

    def plan(self, target, completed=()):
        result = []
        finished = set(completed)
        pending = []

        def visit(code):
            if code in finished:
                return
            if code in pending:
                raise ValueError(tuple(pending[pending.index(code):] + [code]))
            pending.append(code)
            for dependency in self.graph[code]:
                visit(dependency)
            pending.pop()
            finished.add(code)
            result.append(code)

        visit(target)
        return result
