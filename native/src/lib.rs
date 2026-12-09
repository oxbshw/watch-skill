//! Native hot paths for Watch Skill.
//!
//! Every function here has a pure-Python twin in the engine, and the engine
//! uses this module only when it imports cleanly: the native wheel is an
//! accelerator, never a requirement, and its answers are held to the Python
//! ones by the engine's own test suite.

pub mod hashes;
pub mod scan;

#[cfg(feature = "python")]
mod python {
    use pyo3::prelude::*;
    use pyo3::types::PyBytes;

    /// Cosine of `query` against each `(blob, dim)` row; `None` for a row
    /// that cannot be read. Releases the GIL while scoring.
    #[pyfunction]
    fn cosine_scores(
        py: Python<'_>,
        query: Vec<f32>,
        rows: Vec<(Bound<'_, PyBytes>, usize)>,
    ) -> Vec<Option<f32>> {
        let owned: Vec<(&[u8], usize)> = rows.iter().map(|(b, d)| (b.as_bytes(), *d)).collect();
        py.detach(|| crate::scan::cosine_scores(&query, &owned))
    }

    /// Hamming distance from `probe` to each hex hash in `others`.
    #[pyfunction]
    fn hamming_many(probe: &str, others: Vec<String>) -> Vec<u32> {
        let refs: Vec<&str> = others.iter().map(String::as_str).collect();
        crate::hashes::hamming_many(probe, &refs)
    }

    #[pymodule]
    fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
        m.add("__version__", env!("CARGO_PKG_VERSION"))?;
        m.add_function(wrap_pyfunction!(cosine_scores, m)?)?;
        m.add_function(wrap_pyfunction!(hamming_many, m)?)?;
        Ok(())
    }
}
