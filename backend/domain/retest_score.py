"""Rank rig re-test combinations by how much they shrink drip-line uncertainty.

The rig curve is a standardized ridge regression on four features
(slope, rain, crosswind, slope x rain).  Here we keep the *design* of that
model and track a Gaussian posterior over its coefficients:

    posterior precision  S_n^-1 = (1/sigma^2) X'X + alpha I
    posterior covariance S_n    = inverse(S_n^-1)

Running one extra condition x changes the predicted-landing variance by

    var_n - var_{n+1} = sigma^2 * (x' S_n x)^2 / (sigma^2 + x' S_n x)

which is the information actually gained at that operating point.  The
planning list favours combinations that cut uncertainty near a span's
protection line, so each candidate is also weighted by how close its
current prediction band sits to the protected strip.
"""
import math

from domain import matrices

FEATURES = ("slope_deg", "rain_mm_h", "crosswind_m_s", "slope_x_rain")
PRIOR_ALPHA = 0.75  # mirror the ridge penalty used by the production fit


def feature_vector(weather):
    slope, rain, wind = weather["slope_deg"], weather["rain_mm_h"], weather["crosswind_m_s"]
    return [slope, rain, wind, slope * rain]


def _gram(x_rows):
    n_features = len(FEATURES)
    gram = [[0.0] * n_features for _ in range(n_features)]
    for x in x_rows:
        for i in range(n_features):
            for j in range(n_features):
                gram[i][j] += x[i] * x[j]
    return gram


def posterior_covariance(x_rows, sigma2):
    """Covariance of the coefficient posterior for the current rig sheet."""
    precision = [[(1.0 / sigma2) * value for value in row] for row in _gram(x_rows)]
    for i in range(len(FEATURES)):
        precision[i][i] += PRIOR_ALPHA
    return matrices.inverse(precision)


def prediction_variance(x, covariance, sigma2):
    projected = sum(x[i] * covariance[i][j] * x[j]
                    for i in range(len(x)) for j in range(len(x)))
    return sigma2 * (1.0 + projected)


def variance_reduction(x, covariance, sigma2):
    """Variance removed at one extra operating condition, in mm^2."""
    projected = sum(x[i] * covariance[i][j] * x[j]
                    for i in range(len(x)) for j in range(len(x)))
    return sigma2 * projected * projected / (sigma2 + projected)


def line_weight(margin_mm, *, scale_mm=150.0):
    """Weight in (0, 1]: 1 on the protection line, decaying with margin."""
    return math.exp(-max(margin_mm, 0.0) / scale_mm)


def score_candidate(candidate, line_margin_mm, sigma2, covariance, history_rows):
    """Return the planning score and an auditable breakdown for one group."""
    x = feature_vector(candidate)
    gain = variance_reduction(x, covariance, sigma2)
    before = prediction_variance(x, covariance, sigma2)
    weight = line_weight(line_margin_mm)
    score = gain * (1.0 + weight)
    return {
        "uncertainty_score": round(score, 4),
        "score_detail": {
            "information_gain_mm2": round(gain, 4),
            "prediction_variance_before_mm2": round(before, 4),
            "prediction_std_before_mm": round(math.sqrt(before), 2),
            "line_margin_mm": round(line_margin_mm, 2),
            "line_proximity_weight": round(weight, 4),
            "residual_sigma_mm": round(math.sqrt(sigma2), 4),
            "prior_alpha": PRIOR_ALPHA,
            "history_rows": history_rows,
        },
    }
