"""Low-stock alerts.

evaluate() is called inside the same transaction that changed a stock level, so the
alert always reflects committed reality. Because that transaction already holds the
row lock on the stock level, two concurrent evaluations for the same product/warehouse
are serialised by the database (no duplicate OPEN alerts).
"""
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Alert, AlertStatus, StockLevel, utcnow

logger = logging.getLogger("stocksense.alerts")


def evaluate(db: Session, level: StockLevel) -> None:
    threshold = level.product.low_stock_threshold
    open_alert = db.scalar(
        select(Alert).where(
            Alert.product_id == level.product_id,
            Alert.warehouse_id == level.warehouse_id,
            Alert.status == AlertStatus.OPEN,
        )
    )
    if level.available <= threshold:
        if open_alert is None:
            db.add(
                Alert(
                    product_id=level.product_id,
                    warehouse_id=level.warehouse_id,
                    available=level.available,
                    threshold=threshold,
                )
            )
            logger.warning(
                "LOW STOCK: product=%s warehouse=%s available=%s threshold=%s",
                level.product.sku, level.warehouse.code, level.available, threshold,
            )
        else:
            open_alert.available = level.available
            open_alert.threshold = threshold
    elif open_alert is not None:
        open_alert.status = AlertStatus.RESOLVED
        open_alert.resolved_at = utcnow()
