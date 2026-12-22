from gate import crossings


def complete(hits, gap=5):
    starts = {}
    for hit in crossings(hits, gap):
        if hit.bib in starts:
            yield hit.bib, hit.second - starts[hit.bib]
        starts[hit.bib] = hit.second


def best(hits):
    result = {}
    for bib, seconds in complete(hits):
        if bib not in result or seconds < result[bib]:
            result[bib] = seconds
    return sorted((time, bib) for bib, time in result.items())
