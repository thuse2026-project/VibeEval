def key(model, options):
    return model.strip().lower(), tuple(sorted(options.items()))


def estimate(options):
    return options.get("layers", 1) * options.get("repeat", 1)
