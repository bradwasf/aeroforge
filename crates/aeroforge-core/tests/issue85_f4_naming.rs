//! Issue #85 F4 (naming nits from the #70 review), without breaking the public API:
//! `CoreError::residual_norm()` reads `LeastSquaresStopped.residual` under the name
//! `LeastSquaresResult::residual_norm` uses; the non-finite-result error of
//! `GridInterp::eval` names the query point again; `RectGrid` is (de)serialisable and
//! re-validated on deserialisation. Reference values are set by construction.
use aeroforge_core::CoreError;
use aeroforge_core::interp::{Extrapolation, GridInterp, RectGrid};
use aeroforge_core::roots::{LeastSquaresOptions, least_squares};

#[test]
fn residual_norm_alias_reads_the_stopped_residual() {
    // r = (x − 1, x − 3) has min ‖r‖ = √2: ftol = 1e-10 is unreachable, so the solver stops
    let f = |x: &[f64], r: &mut [f64]| {
        r[0] = x[0] - 1.0;
        r[1] = x[0] - 3.0;
    };
    let opts = LeastSquaresOptions {
        ftol: 1e-10,
        max_iter: 200,
    };
    let e = least_squares(f, &[7.0], 2, &opts).unwrap_err();
    let CoreError::LeastSquaresStopped { residual, .. } = &e else {
        panic!("{e:?}")
    };
    assert_eq!(
        e.residual_norm().map(f64::to_bits),
        Some(residual.to_bits())
    );
    assert_eq!(CoreError::InvalidInput("x".into()).residual_norm(), None);
}

#[test]
fn grid_interp_non_finite_result_names_the_query() {
    // values (0, 1e308) on [0, 1], linear extrapolation to x = 10 gives 1e309 -> inf
    let g = GridInterp::new(
        vec![vec![0.0, 1.0]],
        vec![0.0, 1e308],
        Extrapolation::Linear,
    )
    .unwrap();
    let e = g.eval(&[10.0]).unwrap_err();
    assert!(matches!(e, CoreError::OutOfDomain(_)), "{e:?}");
    let msg = e.to_string();
    assert!(
        msg.contains("not finite") && msg.contains("[10.0]"),
        "{msg}"
    );
}

#[test]
fn rect_grid_serde_round_trip_and_validation() {
    let g = RectGrid::new(
        vec![vec![0.0, 1.0, 2.5], vec![-1.0, 1.0]],
        Extrapolation::Clamp,
    )
    .unwrap();
    let s = serde_json::to_string(&g).unwrap();
    let back: RectGrid = serde_json::from_str(&s).unwrap();
    assert_eq!(back, g);
    assert_eq!(back.size(), 6);
    // an unsorted axis is rejected on deserialisation, as by RectGrid::new
    let bad = s.replace("[0.0,1.0,2.5]", "[0.0,2.5,1.0]");
    assert_ne!(bad, s);
    assert!(serde_json::from_str::<RectGrid>(&bad).is_err());
}
