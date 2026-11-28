"""Fit a standardized ridge curve with an explicit slope × rainfall term."""
import math
from statistics import mean

import numpy as np
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

from core.errors import DomainError

COVARIATES = ("slope_deg", "rain_mm_h", "crosswind_m_s")
FEATURES = ("slope_deg", "rain_mm_h", "crosswind_m_s", "slope_x_rain")


def vector(observation):
    slope, rain, wind = (observation[field] for field in COVARIATES)
    return [slope, rain, wind, slope * rain]


def fit_curve(rows):
    sessions = sorted({(row["measured_on"], row["rig_session"]) for row in rows})
    if len(sessions) < 4 or len(rows) < 20:
        raise DomainError(409, "At least 20 readings across four rig sessions are required")
    last_day = sessions[-1][0]
    training = [row for row in rows if row["measured_on"] < last_day]
    holdout = [row for row in rows if row["measured_on"] == last_day]
    if len(training) < 15 or len(holdout) < 5:
        raise DomainError(409, "Latest rig day must provide five independent validation readings")

    limits = {
        field: [min(row[field] for row in training), max(row[field] for row in training)]
        for field in COVARIATES
    }
    if any(low == high for low, high in limits.values()):
        raise DomainError(409, "Training observations must vary slope, rain and crosswind")
    if any(not all(low <= row[field] <= high for field, (low, high) in limits.items()) for row in holdout):
        raise DomainError(409, "Held-out rain day must stay within the training limits")

    x = [vector(row) for row in training]
    y = [row["landing_mm"] for row in training]
    scaler = StandardScaler()
    ridge = Ridge(alpha=0.75).fit(scaler.fit_transform(x), y)
    predicted = ridge.predict(scaler.transform([vector(row) for row in holdout]))
    actual = np.asarray([row["landing_mm"] for row in holdout])
    residuals = sorted(abs(actual - predicted).tolist())
    return {
        "algorithm": "standardized ridge with slope × rain interaction",
        "feature_order": list(FEATURES),
        "centers": scaler.mean_.tolist(),
        "scales": scaler.scale_.tolist(),
        "coefficients": ridge.coef_.tolist(),
        "intercept_mm": float(ridge.intercept_),
        "training_limits": limits,
        "training_rows": len(training),
        "holdout_rows": len(holdout),
        "holdout_date": last_day.isoformat(),
        "holdout_mae_mm": round(mean(residuals), 2),
        "holdout_p90_absolute_error_mm": math.ceil(residuals[math.ceil(0.9 * len(residuals)) - 1]),
    }


def predict_mm(model, weather):
    for field, (low, high) in model["training_limits"].items():
        if not low <= weather[field] <= high:
            raise DomainError(409, f"{field} lies outside the rig calibration range")
    normalized = (
        (value - center) / scale
        for value, center, scale in zip(vector(weather), model["centers"], model["scales"], strict=True)
    )
    estimate = model["intercept_mm"] + sum(
        value * coefficient for value, coefficient in zip(normalized, model["coefficients"], strict=True)
    )
    return round(max(0, estimate), 2)
