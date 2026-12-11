//! Rigid-body mass properties.
//!
//! Inertia convention (Stevens, Lewis & Johnson 2016, ch. 1, rigid-body equations):
//! moments `Ixx = ∫(y²+z²)dm`, … and **products defined positive** `Ixy = ∫xy dm`,
//! `Ixz = ∫xz dm`, `Iyz = ∫yz dm`, so the inertia tensor about the CG in body axes is
//!
//! ```text
//!     J = [  Ixx  −Ixy  −Ixz ]
//!         [ −Ixy   Iyy  −Iyz ]
//!         [ −Ixz  −Iyz   Izz ]
//! ```
//! All values in kg·m² about the CG, body FRD axes. CG position in the structural frame
//! (x aft, y right, z up; docs/conventions.md).
use crate::error::{DynamicsError, Result};
use aeroforge_core::{Mat3, Vec3};
use serde::{Deserialize, Serialize};

/// `D = diag(−1, 1, −1)`: structural (x aft, z up) ↔ body (x fwd, z down) axis flip.
pub fn struct_to_body_axes(v: &Vec3) -> Vec3 {
    Vec3::new(-v.x, v.y, -v.z)
}

/// Inertia moments and products (kg·m²) about the CG in body FRD axes; products positive
/// convention (see module docs). Products default to zero.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Inertia {
    /// ∫(y²+z²) dm.
    pub ixx: f64,
    /// ∫(x²+z²) dm.
    pub iyy: f64,
    /// ∫(x²+y²) dm.
    pub izz: f64,
    /// ∫xy dm.
    #[serde(default)]
    pub ixy: f64,
    /// ∫xz dm (non-zero for most aircraft; `Ixz > 0` when the principal axis is nose-down).
    #[serde(default)]
    pub ixz: f64,
    /// ∫yz dm.
    #[serde(default)]
    pub iyz: f64,
}

impl Inertia {
    /// Tensor `J` (kg·m²).
    pub fn tensor(&self) -> Mat3 {
        Mat3::new(
            self.ixx, -self.ixy, -self.ixz, -self.ixy, self.iyy, -self.iyz, -self.ixz, -self.iyz,
            self.izz,
        )
    }

    /// From a symmetric tensor `J` (kg·m²).
    pub fn from_tensor(j: &Mat3) -> Self {
        Self {
            ixx: j[(0, 0)],
            iyy: j[(1, 1)],
            izz: j[(2, 2)],
            ixy: -j[(0, 1)],
            ixz: -j[(0, 2)],
            iyz: -j[(1, 2)],
        }
    }
}

/// Mass, CG location and inertia of a rigid body (constant during a simulation).
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct MassProperties {
    /// Mass (kg), > 0.
    pub mass: f64,
    /// CG position in the structural frame (m; x aft, y right, z up).
    pub cg_struct: [f64; 3],
    /// Inertia about the CG, body axes (kg·m²).
    pub inertia: Inertia,
}

impl MassProperties {
    /// Validate: positive finite mass, finite CG, symmetric positive-definite tensor satisfying
    /// the triangle inequalities of principal moments (`I1 + I2 ≥ I3`, rounding slack 1e-9).
    pub fn validate(&self) -> Result<()> {
        if !(self.mass.is_finite() && self.mass > 0.0) {
            return Err(DynamicsError::InvalidModel(format!(
                "mass must be finite and > 0, got {}",
                self.mass
            )));
        }
        if self.cg_struct.iter().any(|v| !v.is_finite()) {
            return Err(DynamicsError::InvalidModel("non-finite CG".into()));
        }
        let j = self.inertia.tensor();
        if j.iter().any(|v| !v.is_finite()) {
            return Err(DynamicsError::InvalidModel("non-finite inertia".into()));
        }
        let eig = j.symmetric_eigenvalues();
        let (mut e0, mut e1, mut e2) = (eig[0], eig[1], eig[2]);
        if e0 > e1 {
            std::mem::swap(&mut e0, &mut e1);
        }
        if e1 > e2 {
            std::mem::swap(&mut e1, &mut e2);
        }
        if e0 > e1 {
            std::mem::swap(&mut e0, &mut e1);
        }
        if e0 <= 0.0 {
            return Err(DynamicsError::InvalidModel(format!(
                "inertia tensor not positive definite (principal moments {e0}, {e1}, {e2})"
            )));
        }
        if e0 + e1 < e2 * (1.0 - 1e-9) {
            return Err(DynamicsError::InvalidModel(format!(
                "principal moments violate the triangle inequality ({e0} + {e1} < {e2})"
            )));
        }
        Ok(())
    }

    /// CG in the structural frame as a vector (m).
    pub fn cg(&self) -> Vec3 {
        Vec3::from(self.cg_struct)
    }

    /// Body-axis vector (m) from the CG to a point given in the structural frame:
    /// `r_b = D·(r_struct − r_cg)`, `D = diag(−1, 1, −1)` (docs/conventions.md).
    pub fn body_arm(&self, r_struct: &Vec3) -> Vec3 {
        struct_to_body_axes(&(r_struct - self.cg()))
    }

    /// Inertia tensor about a point `p` (structural frame, m), body axes, by the parallel-axis
    /// theorem `J_p = J_cg + m (|d|² I − d dᵀ)`, `d` = body-axis vector CG → p.
    pub fn inertia_about(&self, p_struct: &Vec3) -> Mat3 {
        let d = self.body_arm(p_struct);
        self.inertia.tensor()
            + self.mass * (Mat3::identity() * d.norm_squared() - d * d.transpose())
    }

    /// Combine items `(mass, cg_struct, inertia about own CG in body axes)` into one body
    /// (parallel-axis theorem). Errors on empty input or non-positive total mass.
    pub fn combine(items: &[MassProperties]) -> Result<MassProperties> {
        let m: f64 = items.iter().map(|i| i.mass).sum();
        if items.is_empty() || m <= 0.0 || !m.is_finite() {
            return Err(DynamicsError::InvalidInput(
                "combine: need items with positive total mass".into(),
            ));
        }
        let cg = items.iter().fold(Vec3::zeros(), |a, i| a + i.mass * i.cg()) / m;
        let mut j = Mat3::zeros();
        for it in items {
            let d = struct_to_body_axes(&(it.cg() - cg));
            j += it.inertia.tensor()
                + it.mass * (Mat3::identity() * d.norm_squared() - d * d.transpose());
        }
        Ok(MassProperties {
            mass: m,
            cg_struct: [cg.x, cg.y, cg.z],
            inertia: Inertia::from_tensor(&j),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn props() -> MassProperties {
        MassProperties {
            mass: 10.0,
            cg_struct: [1.0, 0.0, 0.2],
            inertia: Inertia {
                ixx: 2.0,
                iyy: 3.0,
                izz: 4.0,
                ixy: 0.1,
                ixz: 0.3,
                iyz: -0.05,
            },
        }
    }

    #[test]
    fn tensor_roundtrip_and_validation() {
        let p = props();
        p.validate().unwrap();
        assert_eq!(Inertia::from_tensor(&p.inertia.tensor()), p.inertia);
        let mut bad = p;
        bad.inertia.izz = 6.0; // 2 + 3 < 6 → triangle inequality fails
        assert!(bad.validate().is_err());
        bad = p;
        bad.mass = 0.0;
        assert!(bad.validate().is_err());
    }

    #[test]
    fn parallel_axis_point_mass() {
        // Analytic: a point mass m at body offset d = (0, 0, −h) (structural +z = up) has, about
        // the reference, Ixx = Iyy = m h², Izz = 0, products 0. Tolerance: rounding (1e-12).
        let p = MassProperties {
            mass: 2.0,
            cg_struct: [0.0, 0.0, 0.5],
            inertia: Inertia {
                ixx: 0.0,
                iyy: 0.0,
                izz: 0.0,
                ixy: 0.0,
                ixz: 0.0,
                iyz: 0.0,
            },
        };
        let j = p.inertia_about(&Vec3::zeros());
        let expect = Mat3::from_diagonal(&Vec3::new(0.5, 0.5, 0.0));
        assert!((j - expect).norm() < 1e-12);
    }

    #[test]
    fn combine_two_masses() {
        // Two 1-kg point masses at struct x = ±1 (body x = ∓1): CG at origin, Iyy = Izz = 2,
        // Ixx = 0 (analytic). Combining then re-expressing about a point must match inertia_about.
        let pm = |x: f64| MassProperties {
            mass: 1.0,
            cg_struct: [x, 0.0, 0.0],
            inertia: Inertia {
                ixx: 0.0,
                iyy: 0.0,
                izz: 0.0,
                ixy: 0.0,
                ixz: 0.0,
                iyz: 0.0,
            },
        };
        let c = MassProperties::combine(&[pm(1.0), pm(-1.0)]).unwrap();
        assert!(c.cg().norm() < 1e-15);
        assert!((c.inertia.iyy - 2.0).abs() < 1e-12 && (c.inertia.izz - 2.0).abs() < 1e-12);
        assert!(c.inertia.ixx.abs() < 1e-12);
        // Asymmetric case: product of inertia from offsets in x and z.
        let a = MassProperties {
            cg_struct: [1.0, 0.0, 1.0],
            ..pm(0.0)
        };
        let b = MassProperties {
            cg_struct: [-1.0, 0.0, -1.0],
            ..pm(0.0)
        };
        let c = MassProperties::combine(&[a, b]).unwrap();
        // body offsets: (−1,0,−1) and (1,0,1): Ixz = Σ m x z = 2 (positive convention).
        assert!((c.inertia.ixz - 2.0).abs() < 1e-12);
    }
}
