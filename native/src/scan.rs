//! Cosine scoring over the vectors stored in the index.
//!
//! The index stores one little-endian blob per row, float32 or float16, and an
//! index that was only ever appended to holds both widths side by side. The
//! numpy path copies every blob into one float32 matrix before it can score,
//! and falls into a per-row Python loop when widths are mixed (650 ms per 100k
//! rows against 218 ms uniform). Here each blob is read in place at its own
//! width, rows are scored in parallel, and nothing is copied.

use half::f16;
use rayon::prelude::*;

/// Element width of a blob holding `dim` values, if it is one we can read.
pub fn width_of(blob_len: usize, dim: usize) -> Option<usize> {
    if dim == 0 {
        return None;
    }
    match blob_len / dim {
        2 if blob_len == dim * 2 => Some(2),
        4 if blob_len == dim * 4 => Some(4),
        _ => None,
    }
}

fn dot_and_norm(query: &[f32], blob: &[u8], width: usize) -> (f32, f32) {
    let mut dot = 0.0f32;
    let mut norm = 0.0f32;
    match width {
        4 => {
            for (q, chunk) in query.iter().zip(blob.chunks_exact(4)) {
                let v = f32::from_le_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]);
                dot += q * v;
                norm += v * v;
            }
        }
        _ => {
            for (q, chunk) in query.iter().zip(blob.chunks_exact(2)) {
                let v = f16::from_le_bytes([chunk[0], chunk[1]]).to_f32();
                dot += q * v;
                norm += v * v;
            }
        }
    }
    (dot, norm.sqrt())
}

/// Cosine of `query` against every blob; `None` for a row whose length does
/// not match its declared dimension or the query's (a corrupt row scores as
/// absent rather than as a wrong number).
pub fn cosine_scores(query: &[f32], rows: &[(&[u8], usize)]) -> Vec<Option<f32>> {
    let query_norm = query.iter().map(|v| v * v).sum::<f32>().sqrt();
    let query_norm = if query_norm == 0.0 { 1.0 } else { query_norm };
    rows.par_iter()
        .map(|(blob, dim)| {
            if *dim != query.len() {
                return None;
            }
            let width = width_of(blob.len(), *dim)?;
            let (dot, norm) = dot_and_norm(query, blob, width);
            let denominator = norm * query_norm;
            Some(if denominator == 0.0 { 0.0 } else { dot / denominator })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn f32_blob(values: &[f32]) -> Vec<u8> {
        values.iter().flat_map(|v| v.to_le_bytes()).collect()
    }

    fn f16_blob(values: &[f32]) -> Vec<u8> {
        values.iter().flat_map(|v| f16::from_f32(*v).to_le_bytes()).collect()
    }

    #[test]
    fn identical_vectors_score_one_at_either_width() {
        let v = [0.5f32, -0.25, 1.0];
        let a = f32_blob(&v);
        let b = f16_blob(&v);
        let scores = cosine_scores(&v, &[(&a, 3), (&b, 3)]);
        assert!((scores[0].unwrap() - 1.0).abs() < 1e-6);
        assert!((scores[1].unwrap() - 1.0).abs() < 1e-3);
    }

    #[test]
    fn orthogonal_vectors_score_zero() {
        let a = f32_blob(&[0.0, 1.0]);
        assert_eq!(cosine_scores(&[1.0, 0.0], &[(&a, 2)])[0], Some(0.0));
    }

    #[test]
    fn a_row_that_does_not_fit_its_dimension_is_absent() {
        let short = vec![0u8; 5];
        let other_dim = f32_blob(&[1.0, 2.0, 3.0]);
        let scores = cosine_scores(&[1.0, 0.0], &[(&short, 2), (&other_dim, 3)]);
        assert_eq!(scores, vec![None, None]);
    }

    #[test]
    fn a_zero_vector_scores_zero_not_nan() {
        let zero = f32_blob(&[0.0, 0.0]);
        assert_eq!(cosine_scores(&[1.0, 0.0], &[(&zero, 2)])[0], Some(0.0));
    }
}
