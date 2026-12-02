"""Small matrix helper used by the re-test posterior (no extra dependencies)."""


def inverse(a):
    """Invert a matrix via Gauss-Jordan elimination with partial pivoting."""
    n = len(a)
    aug = [list(a[i]) + [1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-12:
            raise ValueError("Matrix is singular")
        aug[col], aug[pivot] = aug[pivot], aug[col]
        divisor = aug[col][col]
        aug[col] = [value / divisor for value in aug[col]]
        for row in range(n):
            if row == col:
                continue
            factor = aug[row][col]
            if factor:
                aug[row] = [value - factor * aug[col][j] for j, value in enumerate(aug[row])]
    return [row[n:] for row in aug]
