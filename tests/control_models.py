"""Synthetic linear aircraft models for control tests.

These are NOT data for any real aircraft. Numbers were chosen by hand to give the usual
mode structure (oscillatory short period and phugoid; Dutch roll, fast roll subsidence and
a slow spiral) and to respect the control-sign convention of docs/conventions.md
(B[q, elevator] < 0, B[p, aileron] < 0, B[r, rudder] < 0). The kinematic rows follow from
linearising the 3-2-1 Euler kinematics and h' = V sin(theta - alpha) about wings-level
flight with theta0 = alpha0 = 0:  theta' = q, phi' = p, psi' = r, h' = V0 (theta - alpha).
"""

import numpy as np

from aeroforge.control.lti import LinearModel

G0 = 9.80665  # m/s^2, standard gravity (exact by definition)
V0 = 50.0  # m/s, synthetic trim airspeed


def longitudinal() -> LinearModel:
    A = np.array([
        # V        alpha    q     theta   h
        [-0.04,    4.0,     0.0,  -G0,    0.0],   # V'
        [-0.0078, -1.2,     1.0,   0.0,   0.0],   # alpha'
        [0.0,     -8.0,    -1.0,   0.0,   0.0],   # q'
        [0.0,      0.0,     1.0,   0.0,   0.0],   # theta'
        [0.0,     -V0,      0.0,   V0,    0.0],   # h'
    ])
    B = np.array([
        # elevator throttle
        [0.0,     4.0],
        [-0.15,   0.0],
        [-12.0,   0.0],
        [0.0,     0.0],
        [0.0,     0.0],
    ])
    return LinearModel.from_arrays(A, B, states=["V", "alpha", "q", "theta", "h"],
                                   inputs=["elevator", "throttle"], name="synthetic_long")


def lateral() -> LinearModel:
    A = np.array([
        # beta   p      r      phi      psi
        [-0.15,  0.0,  -1.0,   G0 / V0, 0.0],  # beta'
        [-8.0,  -6.0,   1.5,   0.0,     0.0],  # p'
        [3.0,   -0.3,  -0.6,   0.0,     0.0],  # r'
        [0.0,    1.0,   0.0,   0.0,     0.0],  # phi'
        [0.0,    0.0,   1.0,   0.0,     0.0],  # psi'
    ])
    B = np.array([
        # aileron rudder
        [0.0,    0.04],
        [-15.0,  1.0],
        [-0.5,  -4.0],
        [0.0,    0.0],
        [0.0,    0.0],
    ])
    return LinearModel.from_arrays(A, B, states=["beta", "p", "r", "phi", "psi"],
                                   inputs=["aileron", "rudder"], name="synthetic_lat")


def full(coupling: float = 0.0) -> LinearModel:
    """Block-diagonal 10-state model; ``coupling`` adds a symmetric off-block term."""
    lo, la = longitudinal(), lateral()
    A = np.zeros((10, 10))
    A[:5, :5], A[5:, 5:] = lo.A, la.A
    A[1, 5] = coupling  # alpha' <- beta
    A[5, 1] = coupling  # beta' <- alpha
    B = np.zeros((10, 4))
    B[:5, :2], B[5:, 2:] = lo.B, la.B
    return LinearModel.from_arrays(A, B, states=[*lo.states, *la.states],
                                   inputs=[*lo.inputs, *la.inputs], name="synthetic_full")
