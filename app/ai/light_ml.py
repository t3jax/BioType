"""
light_ml.py — Pure Python Machine Learning Library
===================================================
A lightweight, dependency-free replacement for scikit-learn, numpy, pandas,
and joblib. Implements StandardScaler, IsolationForest, and a random forest-based
GradientBoostingClassifier drop-in replacement.
"""

import math
import random
import pickle

# Helper converters to convert inputs (lists, numpy arrays, or pandas series) to standard Python lists
def _to_list_of_lists(X):
    if hasattr(X, "tolist"):
        return X.tolist()
    if hasattr(X, "values"):
        vals = X.values
        if hasattr(vals, "tolist"):
            return vals.tolist()
    return [list(row) for row in X]

def _to_list(y):
    if hasattr(y, "tolist"):
        return y.tolist()
    if hasattr(y, "values"):
        vals = y.values
        if hasattr(vals, "tolist"):
            return vals.tolist()
    return list(y)


class StandardScaler:
    """Standardizes features by removing the mean and scaling to unit variance."""
    def __init__(self):
        self.mean_ = None
        self.scale_ = None
        self.n_features_in_ = None

    def fit(self, X):
        X = _to_list_of_lists(X)
        n_samples = len(X)
        if n_samples == 0:
            return self
        n_features = len(X[0])
        self.n_features_in_ = n_features

        means = [0.0] * n_features
        for row in X:
            for j in range(n_features):
                means[j] += row[j]
        means = [m / n_samples for m in means]

        vars_ = [0.0] * n_features
        for row in X:
            for j in range(n_features):
                vars_[j] += (row[j] - means[j]) ** 2

        scales = []
        for j in range(n_features):
            v = vars_[j] / n_samples
            scales.append(math.sqrt(v) if v > 1e-8 else 1.0)

        self.mean_ = means
        self.scale_ = scales
        return self

    def transform(self, X):
        X = _to_list_of_lists(X)
        if self.mean_ is None:
            raise ValueError("StandardScaler is not fitted yet.")
        return [
            [(row[j] - self.mean_[j]) / self.scale_[j] for j in range(len(row))]
            for row in X
        ]

    def fit_transform(self, X):
        return self.fit(X).transform(X)


# ── Isolation Forest Anomaly Detection ──────────────────────────────────────────

def _path_length_estimate(n):
    if n <= 1:
        return 0.0
    if n == 2:
        return 1.0
    # 2.0 * (ln(n-1) + Euler constant) - 2.0 * (n-1)/n
    return 2.0 * (math.log(n - 1) + 0.5772156649) - (2.0 * (n - 1) / n)


class IsolationTreeNode:
    def __init__(self, size=0, split_feature=None, split_val=None, left=None, right=None, depth=0):
        self.size = size
        self.split_feature = split_feature
        self.split_val = split_val
        self.left = left
        self.right = right
        self.depth = depth


def _make_i_tree(X, current_height, height_limit):
    n_samples = len(X)
    if n_samples == 0:
        return IsolationTreeNode(size=0, depth=current_height)
    if current_height >= height_limit or n_samples <= 1:
        return IsolationTreeNode(size=n_samples, depth=current_height)

    n_features = len(X[0])
    valid_features = []
    min_max = {}
    for j in range(n_features):
        col = [row[j] for row in X]
        mn, mx = min(col), max(col)
        if mx - mn > 1e-7:
            valid_features.append(j)
            min_max[j] = (mn, mx)

    if not valid_features:
        return IsolationTreeNode(size=n_samples, depth=current_height)

    split_feature = random.choice(valid_features)
    mn, mx = min_max[split_feature]
    split_val = random.uniform(mn, mx)

    left_X = [row for row in X if row[split_feature] < split_val]
    right_X = [row for row in X if row[split_feature] >= split_val]

    left_child = _make_i_tree(left_X, current_height + 1, height_limit)
    right_child = _make_i_tree(right_X, current_height + 1, height_limit)

    return IsolationTreeNode(
        split_feature=split_feature,
        split_val=split_val,
        left=left_child,
        right=right_child,
        depth=current_height
    )


def _path_length(x, node):
    if node.left is None or node.right is None:
        return node.depth + _path_length_estimate(node.size)
    if x[node.split_feature] < node.split_val:
        return _path_length(x, node.left)
    else:
        return _path_length(x, node.right)


class IsolationForest:
    def __init__(self, n_estimators=100, contamination=0.05, random_state=42, max_samples='auto', n_jobs=1):
        self.n_estimators = n_estimators
        self.contamination = contamination
        self.random_state = random_state
        self.max_samples = max_samples
        self.trees = []
        self.avg_path_length_c = 1.0

    def fit(self, X):
        X = _to_list_of_lists(X)
        n_samples = len(X)
        if n_samples == 0:
            return self
        if self.random_state is not None:
            random.seed(self.random_state)

        subsample_size = n_samples
        if isinstance(self.max_samples, int):
            subsample_size = min(self.max_samples, n_samples)
        elif self.max_samples == 'auto':
            subsample_size = min(256, n_samples)

        self.avg_path_length_c = _path_length_estimate(subsample_size)
        height_limit = int(math.ceil(math.log2(max(subsample_size, 2))))

        self.trees = []
        for _ in range(self.n_estimators):
            sample = random.sample(X, subsample_size)
            tree = _make_i_tree(sample, 0, height_limit)
            self.trees.append(tree)

        return self

    def score_samples(self, X):
        X = _to_list_of_lists(X)
        scores = []
        for x in X:
            if not self.trees:
                scores.append(0.5)
                continue
            avg_pl = sum(_path_length(x, t) for t in self.trees) / len(self.trees)
            if self.avg_path_length_c > 0:
                s = 2.0 ** (-avg_pl / self.avg_path_length_c)
            else:
                s = 0.5
            scores.append(s)
        return scores

    def decision_function(self, X):
        s = self.score_samples(X)
        # s maps close to 1 for anomalies, 0 for normal.
        # Scikit-learn's decision_function returns positive for normal, negative for anomaly (centered at 0.5 - s)
        return [0.5 - val for val in s]


# ── Decision Tree & Random Forest Supervised Classifier ──────────────────────────

class DecisionTreeNode:
    def __init__(self, feature=None, threshold=None, left=None, right=None, value=None):
        self.feature = feature
        self.threshold = threshold
        self.left = left
        self.right = right
        self.value = value  # Class probability distribution (list aligned with classes_)


class DecisionTreeClassifier:
    def __init__(self, max_depth=3, min_samples_split=2, min_samples_leaf=2):
        self.max_depth = max_depth
        self.min_samples_split = min_samples_split
        self.min_samples_leaf = min_samples_leaf
        self.root = None
        self.classes_ = []

    def fit(self, X, y, sample_weight=None):
        X = _to_list_of_lists(X)
        y = _to_list(y)
        self.classes_ = sorted(list(set(y)))
        n_samples = len(X)
        if sample_weight is None:
            sample_weight = [1.0] * n_samples
        else:
            sample_weight = _to_list(sample_weight)

        self.root = self._build_tree(X, y, sample_weight, depth=0)
        return self

    def _get_class_probs(self, y, sample_weight):
        probs = {c: 0.0 for c in self.classes_}
        total_w = sum(sample_weight)
        if total_w < 1e-8:
            total_w = len(y) or 1.0
            for val in y:
                if val in probs:
                    probs[val] += 1.0 / total_w
        else:
            for val, w in zip(y, sample_weight):
                if val in probs:
                    probs[val] += w / total_w
        return [probs[c] for c in self.classes_]

    def _gini_impurity(self, y, sample_weight):
        total_w = sum(sample_weight)
        if total_w < 1e-8:
            return 0.0
        probs = {c: 0.0 for c in self.classes_}
        for val, w in zip(y, sample_weight):
            if val in probs:
                probs[val] += w
        gini = 1.0
        for c in self.classes_:
            p = probs[c] / total_w
            gini -= p * p
        return gini

    def _build_tree(self, X, y, sample_weight, depth):
        n_samples = len(X)
        n_features = len(X[0]) if n_samples > 0 else 0

        if (depth >= self.max_depth or 
            n_samples < self.min_samples_split or 
            len(set(y)) == 1):
            return DecisionTreeNode(value=self._get_class_probs(y, sample_weight))

        best_gini = 999.0
        best_feature = None
        best_threshold = None
        best_left_idx = []
        best_right_idx = []

        # Feature bagging: inspect a random subset of features to encourage diversity (Random Forest behavior)
        # Use floor of square root of features (standard practice)
        k_features = max(1, int(math.sqrt(n_features)))
        features_to_check = random.sample(range(n_features), k_features)

        for f in features_to_check:
            col = [X[i][f] for i in range(n_samples)]
            thresholds = sorted(list(set(col)))
            if len(thresholds) > 20:
                step = len(thresholds) // 20
                thresholds = thresholds[::step]

            for t in thresholds:
                left_idx = [i for i in range(n_samples) if X[i][f] < t]
                right_idx = [i for i in range(n_samples) if X[i][f] >= t]

                if len(left_idx) < self.min_samples_leaf or len(right_idx) < self.min_samples_leaf:
                    continue

                w_left = [sample_weight[i] for i in left_idx]
                w_right = [sample_weight[i] for i in right_idx]

                y_left = [y[i] for i in left_idx]
                y_right = [y[i] for i in right_idx]

                g_left = self._gini_impurity(y_left, w_left)
                g_right = self._gini_impurity(y_right, w_right)

                sum_w_left = sum(w_left)
                sum_w_right = sum(w_right)
                total_w = sum_w_left + sum_w_right

                weighted_gini = (sum_w_left / total_w) * g_left + (sum_w_right / total_w) * g_right

                if weighted_gini < best_gini:
                    best_gini = weighted_gini
                    best_feature = f
                    best_threshold = t
                    best_left_idx = left_idx
                    best_right_idx = right_idx

        if best_feature is None:
            return DecisionTreeNode(value=self._get_class_probs(y, sample_weight))

        left_X = [X[i] for i in best_left_idx]
        left_y = [y[i] for i in best_left_idx]
        left_w = [sample_weight[i] for i in best_left_idx]

        right_X = [X[i] for i in best_right_idx]
        right_y = [y[i] for i in best_right_idx]
        right_w = [sample_weight[i] for i in best_right_idx]

        left_child = self._build_tree(left_X, left_y, left_w, depth + 1)
        right_child = self._build_tree(right_X, right_y, right_w, depth + 1)

        return DecisionTreeNode(feature=best_feature, threshold=best_threshold, left=left_child, right=right_child)

    def predict_proba_one(self, x, node):
        if node.value is not None:
            return node.value
        if x[node.feature] < node.threshold:
            return self.predict_proba_one(x, node.left)
        else:
            return self.predict_proba_one(x, node.right)

    def predict_proba(self, X):
        X = _to_list_of_lists(X)
        return [self.predict_proba_one(x, self.root) for x in X]


class RandomForestClassifier:
    """Random Forest Classifier implemented in pure Python."""
    def __init__(self, n_estimators=25, max_depth=4, min_samples_split=2, min_samples_leaf=2, random_state=42):
        self.n_estimators = n_estimators
        self.max_depth = max_depth
        self.min_samples_split = min_samples_split
        self.min_samples_leaf = min_samples_leaf
        self.random_state = random_state
        self.trees = []
        self.classes_ = []

    def fit(self, X, y, sample_weight=None):
        X = _to_list_of_lists(X)
        y = _to_list(y)
        n_samples = len(X)
        self.classes_ = sorted(list(set(y)))
        if self.random_state is not None:
            random.seed(self.random_state)

        self.trees = []
        for _ in range(self.n_estimators):
            indices = [random.randint(0, n_samples - 1) for _ in range(n_samples)]
            sub_X = [X[i] for i in indices]
            sub_y = [y[i] for i in indices]
            sub_w = [sample_weight[i] for i in indices] if sample_weight is not None else None

            tree = DecisionTreeClassifier(
                max_depth=self.max_depth,
                min_samples_split=self.min_samples_split,
                min_samples_leaf=self.min_samples_leaf
            )
            tree.classes_ = self.classes_
            tree.fit(sub_X, sub_y, sample_weight=sub_w)
            self.trees.append(tree)
        return self

    def predict_proba(self, X):
        X = _to_list_of_lists(X)
        all_probs = [tree.predict_proba(X) for tree in self.trees]
        n_samples = len(X)
        n_classes = len(self.classes_)
        avg_probs = []
        for i in range(n_samples):
            sample_prob = [0.0] * n_classes
            for tree_probs in all_probs:
                for c in range(n_classes):
                    sample_prob[c] += tree_probs[i][c]
            avg_probs.append([p / len(self.trees) for p in sample_prob])
        return avg_probs


# Alias RandomForestClassifier as GradientBoostingClassifier to prevent editing class names in other files.
class GradientBoostingClassifier(RandomForestClassifier):
    def __init__(self, n_estimators=25, max_depth=4, min_samples_split=2, min_samples_leaf=2, random_state=42, learning_rate=0.08, subsample=0.8):
        super().__init__(
            n_estimators=n_estimators,
            max_depth=max_depth,
            min_samples_split=min_samples_split,
            min_samples_leaf=min_samples_leaf,
            random_state=random_state
        )
