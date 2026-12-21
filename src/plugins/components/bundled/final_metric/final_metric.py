"""Average the final recorded metric across independent training runs."""


def evaluate(results, params):
    return results.final_metric(params["metric"])


def intermediate(results, params):
    return results.metric_progress(params["metric"])
