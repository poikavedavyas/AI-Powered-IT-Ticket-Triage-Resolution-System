from pathlib import Path
import pandas as pd

from src.classifier import TicketClassifier
from src.generate_tickets import build_dataset


def test_phase1_and_phase2_smoke() -> None:
    csv_path = Path("data/it_tickets_850.csv")
    if csv_path.exists():
        df = pd.read_csv(csv_path)
    else:
        df, _ = build_dataset(num_records=120, seed=42)

    assert len(df) >= 120
    clf = TicketClassifier()
    metrics = clf.fit(df)
    assert metrics["targets"]["category"]["accuracy"] > 0.5

    sample = df.iloc[0].to_dict()
    pred = clf.predict_ticket(sample)
    assert pred.category.label != ""
    assert 0.0 <= pred.category.confidence <= 1.0
    assert pred.recommended_action != ""