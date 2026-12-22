# canary-module: driftline.ml.features
# canary-rule: leakage-columns
import pandas as pd

from driftline.ml.schema import DELIVERED


def transit_days(orders: pd.DataFrame) -> pd.Series:
    return (orders[DELIVERED] - orders["order_purchase_timestamp"]).dt.days
