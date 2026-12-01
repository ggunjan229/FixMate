"""Tune, compare, evaluate, and publish the seven allocation classifiers."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.base import clone
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import ExtraTreesClassifier, GradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    balanced_accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
    roc_curve,
)
from sklearn.model_selection import GridSearchCV, GroupKFold, GroupShuffleSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.tree import DecisionTreeClassifier
from xgboost import XGBClassifier

import my_ml_core

ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "smart_worker_allocation_20000_v2 (2).csv"
ARTIFACT_DIR = ROOT / "outputs" / "dispatch_engine"
DISPATCH_MODEL_PATH = Path(__file__).resolve().with_name("model.joblib")
APP_MODEL_PATH = ROOT / "model.joblib"
REPORT_PATH = ROOT / "evaluation_report.json"
RANDOM_STATE = 42
TEST_SIZE = 0.20
CV_FOLDS = 5


def candidate_models() -> dict[str, object]:
    """Return the seven estimator families reported in the chapter."""
    return {
        "logistic_regression": LogisticRegression(max_iter=2000, random_state=RANDOM_STATE),
        "decision_tree": DecisionTreeClassifier(random_state=RANDOM_STATE),
        "random_forest": RandomForestClassifier(
            n_estimators=250, random_state=RANDOM_STATE, n_jobs=1
        ),
        "extra_trees": ExtraTreesClassifier(
            n_estimators=250, random_state=RANDOM_STATE, n_jobs=1
        ),
        "gradient_boosting": GradientBoostingClassifier(random_state=RANDOM_STATE),
        "lightgbm": LGBMClassifier(
            random_state=RANDOM_STATE, verbosity=-1, n_jobs=1
        ),
        "xgboost": XGBClassifier(
            objective="binary:logistic",
            eval_metric="logloss",
            tree_method="hist",
            random_state=RANDOM_STATE,
            n_jobs=1,
        ),
    }


def parameter_grids() -> dict[str, list[dict[str, list]]]:
    """Small, explicit search spaces; selection never looks at the test set."""
    return {
        "logistic_regression": [{
            "model__C": [0.1, 1.0, 10.0],
            "model__class_weight": [None, "balanced"],
        }],
        "decision_tree": [{
            "model__max_depth": [6, 10, None],
            "model__min_samples_leaf": [2, 8],
        }],
        "random_forest": [{
            "model__max_depth": [None, 16],
            "model__min_samples_leaf": [2, 5],
        }],
        "extra_trees": [{
            "model__max_depth": [None, 16],
            "model__min_samples_leaf": [2, 5],
        }],
        "gradient_boosting": [{
            "model__n_estimators": [100, 200],
            "model__learning_rate": [0.05, 0.1],
        }],
        "lightgbm": [{
            "model__n_estimators": [150, 300],
            "model__learning_rate": [0.03, 0.07],
        }],
        "xgboost": [{
            "model__n_estimators": [150, 300],
            "model__max_depth": [4, 6],
            "model__learning_rate": [0.03, 0.08],
        }],
    }


def build_pipeline(model) -> Pipeline:
    preprocessor = ColumnTransformer(
        transformers=[
            ("numeric", StandardScaler(), my_ml_core.NUMERIC_FEATURES + my_ml_core.ENGINEERED_FEATURES),
            (
                "categorical",
                OneHotEncoder(handle_unknown="ignore", sparse_output=False),
                my_ml_core.CATEGORICAL_FEATURES,
            ),
        ],
        remainder="drop",
    )
    return Pipeline([("preprocess", preprocessor), ("model", model)])


def _tune_model(name: str, model, grid: list[dict[str, list]], X, y, groups):
    """Select parameters with booking-grouped CV on training bookings only."""
    search = GridSearchCV(
        estimator=build_pipeline(model),
        param_grid=grid,
        scoring="roc_auc",
        cv=GroupKFold(n_splits=CV_FOLDS),
        n_jobs=1,
        refit=False,
        return_train_score=False,
        error_score="raise",
    )
    search.fit(X, y, groups=groups)
    best_index = int(search.best_index_)
    best_params = search.best_params_
    estimator_params = {
        key.removeprefix("model__"): value for key, value in best_params.items()
    }
    tuned_model = clone(model).set_params(**estimator_params)
    return tuned_model, {
        "best_params": best_params,
        "mean_roc_auc": float(search.cv_results_["mean_test_score"][best_index]),
        "std_roc_auc": float(search.cv_results_["std_test_score"][best_index]),
        "parameter_combinations_tested": len(search.cv_results_["params"]),
    }


def _dataset_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def train_and_evaluate() -> dict:
    """Tune seven models, score a grouped holdout, and write deployable artifacts."""
    if not DATA_PATH.exists():
        raise FileNotFoundError(f"Allocation dataset not found: {DATA_PATH}")

    raw = pd.read_csv(DATA_PATH)
    my_ml_core.validate_schema(raw, require_target=True)
    source_rows = len(raw)
    # The serving API only ranks verified workers. Training on the same eligible
    # population avoids teaching the model from workers that can never be scored.
    frame = raw.loc[raw["is_verified"].astype(int) == 1].copy().reset_index(drop=True)
    if frame.empty:
        raise ValueError("No verified worker rows remain after eligibility filtering")
    frame = my_ml_core.add_relative_features(frame, group_col=my_ml_core.GROUP_COLUMN)
    X = frame[my_ml_core.FEATURE_COLUMNS]
    y = frame[my_ml_core.TARGET_COLUMN].astype(int)
    groups = frame[my_ml_core.GROUP_COLUMN]
    if y.nunique() != 2:
        raise ValueError("Training needs both successful and unsuccessful completion labels")
    if groups.nunique() < CV_FOLDS + 1:
        raise ValueError(f"Need at least {CV_FOLDS + 1} distinct bookings for grouped validation")

    splitter = GroupShuffleSplit(n_splits=1, test_size=TEST_SIZE, random_state=RANDOM_STATE)
    train_indices, test_indices = next(splitter.split(X, y, groups=groups))
    X_train, X_test = X.iloc[train_indices], X.iloc[test_indices]
    y_train, test_y = y.iloc[train_indices], y.iloc[test_indices]
    train_groups = groups.iloc[train_indices]
    test_groups = groups.iloc[test_indices]
    if set(train_groups) & set(test_groups):
        raise AssertionError("Booking groups leaked across the train/test split")

    tuned_models: dict[str, object] = {}
    cv_results: dict[str, dict] = {}
    benchmark: dict[str, dict] = {}
    roc_data = {}
    model_grids = parameter_grids()

    for name, model in candidate_models().items():
        tuned_model, cv_summary = _tune_model(
            name, model, model_grids[name], X_train, y_train, train_groups
        )
        tuned_models[name] = tuned_model
        pipeline = build_pipeline(tuned_model)
        pipeline.fit(X_train, y_train)
        probabilities = pipeline.predict_proba(X_test)[:, 1]
        predictions = (probabilities >= 0.5).astype(int)
        benchmark[name] = {
            "accuracy": float(accuracy_score(test_y, predictions)),
            "balanced_accuracy": float(balanced_accuracy_score(test_y, predictions)),
            "precision": float(precision_score(test_y, predictions, zero_division=0)),
            "recall": float(recall_score(test_y, predictions, zero_division=0)),
            "f1": float(f1_score(test_y, predictions, zero_division=0)),
            "roc_auc": float(roc_auc_score(test_y, probabilities)),
            "average_precision": float(average_precision_score(test_y, probabilities)),
            "cv_mean_roc_auc": cv_summary["mean_roc_auc"],
            "cv_std_roc_auc": cv_summary["std_roc_auc"],
            "best_params": cv_summary["best_params"],
        }
        cv_results[name] = cv_summary
        false_positive_rate, true_positive_rate, _ = roc_curve(test_y, probabilities)
        roc_data[name] = (false_positive_rate, true_positive_rate, benchmark[name]["roc_auc"])

    selected_name = max(cv_results, key=lambda key: cv_results[key]["mean_roc_auc"])
    selected_pipeline = build_pipeline(tuned_models[selected_name])
    selected_pipeline.fit(X_train, y_train)
    selected_probabilities = selected_pipeline.predict_proba(X_test)[:, 1]
    selected_predictions = (selected_probabilities >= 0.5).astype(int)
    ranking_input = pd.DataFrame({
        my_ml_core.GROUP_COLUMN: test_groups.to_numpy(),
        "score": selected_probabilities,
        "label": test_y.to_numpy(),
    })
    ranking_metrics = my_ml_core.evaluate_ranking(
        ranking_input, "score", "label", my_ml_core.GROUP_COLUMN
    )
    selected_confusion = confusion_matrix(test_y, selected_predictions).tolist()

    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    trained_at = datetime.now(timezone.utc).isoformat()
    report = {
        "selected_model": selected_name,
        "model_comparison": benchmark,
        "cv_model_comparison": cv_results,
        "selected_test_metrics": benchmark[selected_name],
        "selected_test_confusion_matrix": selected_confusion,
        "ranking_metrics": ranking_metrics,
        "dataset": {
            "file": DATA_PATH.name,
            "sha256": _dataset_sha256(DATA_PATH),
            "source_rows": source_rows,
            "verified_rows_used": int(len(frame)),
            "booking_groups": int(groups.nunique()),
            "provenance": "Not documented in the repository; do not describe as verified real transactions.",
            "eligibility_filter": "is_verified == 1, matching live worker eligibility",
        },
        "split": {
            "method": "GroupShuffleSplit by booking_id",
            "test_size": TEST_SIZE,
            "train_rows": int(len(train_indices)),
            "test_rows": int(len(test_indices)),
            "train_booking_groups": int(train_groups.nunique()),
            "test_booking_groups": int(test_groups.nunique()),
            "cv": f"{CV_FOLDS}-fold GroupKFold on training booking groups",
            "model_selection_metric": "mean cross-validated ROC-AUC",
            "classification_threshold": 0.5,
        },
        "trained_at_utc": trained_at,
    }
    artifact = {
        "pipeline": selected_pipeline,
        "model_name": selected_name,
        "feature_columns": my_ml_core.FEATURE_COLUMNS,
        "test_metrics": benchmark[selected_name],
        "ranking_metrics": ranking_metrics,
        "trained_at_utc": trained_at,
        "training_data_sha256": report["dataset"]["sha256"],
    }
    # This artifact powers both the existing instant ranking flow and the
    # global batch solver after the user explicitly runs the benchmark.
    joblib.dump(artifact, DISPATCH_MODEL_PATH)
    joblib.dump(artifact, APP_MODEL_PATH)
    report_json = json.dumps(report, indent=2)
    REPORT_PATH.write_text(report_json, encoding="utf-8")
    (ARTIFACT_DIR / "evaluation_report.json").write_text(report_json, encoding="utf-8")
    pd.DataFrame.from_dict(benchmark, orient="index").rename_axis("model").to_csv(
        ARTIFACT_DIR / "benchmark.csv"
    )

    figure, axis = plt.subplots(figsize=(8, 6))
    for name, (false_positive_rate, true_positive_rate, auc_value) in roc_data.items():
        axis.plot(false_positive_rate, true_positive_rate, label=f"{name} (AUC={auc_value:.3f})")
    axis.plot([0, 1], [0, 1], "--", color="#777", label="Chance")
    axis.set(xlabel="False positive rate", ylabel="True positive rate",
             title="Booking-grouped holdout ROC curves")
    axis.legend(loc="lower right", fontsize=8)
    axis.grid(alpha=0.2)
    figure.tight_layout()
    figure.savefig(ARTIFACT_DIR / "roc_curves.png", dpi=160)
    plt.close(figure)

    normalized = confusion_matrix(test_y, selected_predictions, normalize="true")
    figure, axis = plt.subplots(figsize=(6, 5))
    image = axis.imshow(normalized, cmap="Blues", vmin=0, vmax=1)
    axis.set(xticks=[0, 1], yticks=[0, 1],
             xticklabels=["Not completed", "Completed"],
             yticklabels=["Not completed", "Completed"],
             xlabel="Predicted label", ylabel="Actual label",
             title=f"Normalized confusion matrix: {selected_name}")
    for row_index in range(2):
        for column_index in range(2):
            axis.text(column_index, row_index, f"{normalized[row_index, column_index]:.3f}",
                      ha="center", va="center",
                      color="white" if normalized[row_index, column_index] > 0.55 else "black")
    figure.colorbar(image, ax=axis, label="Row proportion")
    figure.tight_layout()
    figure.savefig(ARTIFACT_DIR / "confusion_matrix.png", dpi=160)
    plt.close(figure)
    return report


def main() -> None:
    report = train_and_evaluate()
    print(f"Selected model: {report['selected_model']}")
    print(json.dumps(report["model_comparison"], indent=2))
    print(f"Artifacts written to: {ARTIFACT_DIR}")
    print(f"Live inference artifacts updated: {APP_MODEL_PATH}, {DISPATCH_MODEL_PATH}")


if __name__ == "__main__":
    main()
