def words(paragraph):
    return paragraph.split()


def layout(paragraphs, width):
    if type(width) is not int or width <= 0:
        raise ValueError("invalid width")
    lines = []
    for paragraph in paragraphs:
        tokens = words(paragraph)
        if not tokens:
            lines.append("")
            continue
        current = ""
        for word in tokens:
            if current and len(current) + 1 + len(word) > width:
                lines.append(current)
                current = ""
            if len(word) > width:
                end = len(word) - len(word) % width
                lines.extend(word[i:i + width] for i in range(0, end, width))
                word = word[end:]
            current = current + " " + word if current else word
        if current:
            lines.append(current)
    return lines
