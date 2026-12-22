def requirements(rows):
    graph = {}
    for code, prerequisites in rows:
        graph[code] = tuple(dict.fromkeys(prerequisites))
    return graph
