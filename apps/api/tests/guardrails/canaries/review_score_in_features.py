# canary-module: driftline.ml.features
# canary-rule: leakage-columns
import pandas as pd


def seller_satisfaction(reviews: pd.DataFrame) -> pd.Series:
    return reviews.groupby("seller_id")["review_score"].mean()
