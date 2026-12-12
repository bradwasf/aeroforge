"""Print the measured quantities behind each check in validation/reports/structures.md.

Run: ``uv run --all-groups python validation/scripts/structures_measure.py`` (the OpenAeroStruct
part needs the ``oas-oracle`` dependency group). It reuses the fixtures of the test modules, so
the printed numbers are those of the checks themselves.
"""
# ruff: noqa: E701, E702
import math
import sys
import warnings
from pathlib import Path

import numpy as np

warnings.simplefilter("ignore")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
import test_structures_beam as tb
import test_structures_section as ts
import test_structures_wingbox as tw

from aeroforge.analyses.structures import CellSection
from aeroforge.analyses.structures.beam import ElementStiffness, PointLoad, solve_cantilever


def rel(a, b): return abs(a / b - 1)
print("== ASM B8.3 example 1")
sec = ts.rect(2.8, 5.8, 0.2, 0.2)
fl = sec.shear_flow(0, 0, 1e5)
print(f"A={sec.enclosed_area:.6f} C={np.sum(sec.lengths):.6f} K={sec.torsion_constant:.6f} tau={np.max(np.abs(fl.q_start)/sec.thickness):.4f} phi={sec.twist_rate(fl,4e6)*60:.6f}")
print("== rectangle closed form")
b,h,tc,tw_,B = 0.7,0.13,1.6e-3,2.5e-3,3e-4
s = ts.rect(b,h,tc,tw_,B); izz,ixx,ixz = s.second_moments
print("Izz rel", rel(izz, 2*b*tc*(h/2)**2+2*tw_*h**3/12+4*B*(h/2)**2), "Ixx rel", rel(ixx, 2*h*tw_*(b/2)**2+2*tc*b**3/12+4*B*(b/2)**2), "J rel", rel(s.torsion_constant, 4*(b*h)**2/(2*b/tc+2*h/tw_)))
# random polygons
worst = [0,0,0]
for seed in range(12):
    rng = np.random.default_rng(seed); c = ts._random_cell(rng, bool(seed%2))
    S,xs,T = rng.uniform(-1e4,1e4), rng.uniform(-.5,1), rng.uniform(-3e3,3e3)
    fx,fz,ty = c.resultants(c.shear_flow(S,xs,T)); sc = abs(S)+abs(T)
    worst[0] = max(worst[0], abs(fx)/sc, rel(fz,S), abs(ty-(-xs*S+T))/sc)
for seed in range(12):
    rng = np.random.default_rng(100+seed); c = ts._random_cell(rng, bool(seed%2))
    S,xs,T = rng.uniform(-1e4,1e4), rng.uniform(-.5,1), rng.uniform(-3e3,3e3)
    r = c.twist_rate(c.shear_flow(S,xs,T), 2.7e10); e = (T-(xs-c.shear_centre_x)*S)/(2.7e10*c.torsion_constant)
    worst[1] = max(worst[1], abs(r-e)/((abs(S)+abs(T))/(2.7e10*c.torsion_constant)))
print("equipollence worst", worst[0], "twist/Bredt worst", worst[1])
print("== beam")
L, EI = tb.L, tb.EI
for n in (1,3,16,64):
    y = np.linspace(0,L,n+1); r = solve_cantilever(y, tb.const(410.), tb.zero, [], tb.stiff(n), 0.)
    print(f" uniform n={n}: tip rel {rel(r.deflection[-1], 410*L**4/(8*EI)):.2e}")
for n in (1,7,64):
    y = np.linspace(0,L,n+1); r = solve_cantilever(y, lambda s,j: 520*(1-s/L), tb.zero, [], tb.stiff(n), 0.)
    print(f" triangular n={n}: tip rel {rel(r.deflection[-1], 520*L**4/(30*EI)):.2e}")
y = np.linspace(0,L,21); r = solve_cantilever(y, tb.zero, tb.zero, [PointLoad(L/4, force=900.)], tb.stiff(20), 0.)
print(f" intermediate point n=20: rel {rel(r.deflection[-1], 900*(L/4)**2*(3*L-L/4)/(6*EI)):.2e}")
y = np.linspace(0,L,33); r = solve_cantilever(y, tb.zero, tb.zero, [PointLoad(L, force=-1250.)], tb.stiff(32), 0.)
print(f" tip point n=32: rel {rel(r.deflection[-1], -1250*L**3/(3*EI)):.2e}")
p0 = 1000.
es, em = [], []
for n in (16,32,64):
    r = solve_cantilever(np.linspace(0,L,n+1), lambda s,j: p0*np.sqrt(np.clip(1-(s/L)**2,0,None)), tb.zero, [], None, 0.)
    es.append(float(rel(r.shear[0], math.pi*p0*L/4))); em.append(float(rel(r.moment[0], p0*L**2/3)))
print(" elliptic S err", es, "orders", [math.log2(es[i]/es[i+1]) for i in range(2)])
print(" elliptic M err", em, "orders", [math.log2(em[i]/em[i+1]) for i in range(2)])
print("== wingbox")
r = tw.sized()
for c in r.cases:
    print(f" {c.case.name}: S0={c.beam.shear[0]:.6f} lift-relief={c.lift_half-c.relief_half:.6f} rel {rel(c.beam.shear[0], c.lift_half-c.relief_half):.2e} margins {c.min_margin_normal:.3e} {c.min_margin_shear:.3e}")
print(" relief iterations", r.relief_iterations, "box half mass", r.box_mass_half)
geo = tw.geometry(); worst = 0.0
for j, ym in enumerate(r.y_mid):
    cc = float(np.interp(ym, geo.y, geo.chord)); tc_, tw2 = r.t_cover[j], r.t_web[j]; hh = .12*cc-tc_; ww = .45*cc
    iw = 2*ww*tc_*(hh/2)**2+2*tw2*hh**3/12
    m = max(max(abs(x.beam.elem_max_moment[j]), abs(x.beam.elem_min_moment[j])) for x in r.cases)
    ex = max(0., (m*hh/(2*tw.MAT.yield_strength)-iw)/hh**2)
    if ex > 0: worst = max(worst, rel(r.cap_area[j], ex))
print(" cap closed form worst rel", worst, "active caps", int(np.sum(r.cap_area > 0)), "of", len(r.cap_area))
ms, ws = [], []
for n in (10,20,40,80):
    x = tw.sized(n); ms.append(float(x.box_mass_half)); ws.append(float(x.cases[0].beam.deflection[-1]))
for name, v in (("mass", ms), ("tip w", ws)):
    d = np.abs(np.diff(v)); print(f" {name}: {v} diffs {d} orders {np.log2(d[:-1]/d[1:])}")
print(" estimator ratio", abs(ms[2]-ms[1])/abs(ms[2]-(2*ms[3]-ms[2])))
print("== OAS")
import test_structures_oas_oracle as to

o = to.oas_wingbox_section(); s = to.matched_cell(); izz, ixx, _ = s.second_moments
print(" OAS", o)
print(f" ours A={s.material_area} A_enc={s.enclosed_area} Iz={izz} Iy={ixx} J={s.torsion_constant}")
print(" rel A", rel(s.material_area, o["A"]), "dA_enc", o["A_enc"]-s.enclosed_area, "-ts tw", -to.T_SKIN*to.T_SPAR, "rel Iz", izz/o["Iz"]-1, "Iy", ixx/o["Iy"]-1, "J", s.torsion_constant/o["J"]-1, "bound", 3*max(to.T_SKIN,to.T_SPAR)/min(to.W,to.H))
ld = to.loads()
for model in ("tube", "wingbox"):
    if model == "tube":
        ro, t = .1, 2e-3; ri = ro-t; pr = {"A": math.pi*(ro**2-ri**2), "Iy": math.pi*(ro**4-ri**4)/4}; pr |= {"Iz": pr["Iy"], "J": 2*pr["Iy"]}
    else: pr = o
    uz, th = to.oas_fem(pr, ld); w, t2 = to.aeroforge_beam(to.E*pr["Iz"], to.G*pr["J"], ld)
    print(f" FEM {model}: tip uz OAS {uz[-1]:.12g} ours {w[-1]:.12g} max|dw|/max|w| {np.max(np.abs(w-uz))/np.max(np.abs(uz)):.2e}; tip th OAS {th[-1]:.12g} ours {t2[-1]:.12g} max|dth|/max {np.max(np.abs(t2-th))/np.max(np.abs(th)):.2e}")
uz, th = to.oas_fem(o, ld); w, t2 = to.aeroforge_beam(to.E*s.effective_izz, to.G*s.torsion_constant, ld)
print(f" matched: w ours/OAS {w[-1]/uz[-1]:.12f} Iz OAS/ours {o['Iz']/s.effective_izz:.12f}; th ratio {t2[-1]/th[-1]:.12f} J ratio {o['J']/s.torsion_constant:.12f}")
# tube props
from openaerostruct.structures.section_properties_tube import SectionPropertiesTube

ro, t, n = .1, 2e-3, 256; R = ro-t/2; ang = 2*np.pi*np.arange(n)/n
c = CellSection(np.column_stack([R*np.cos(ang), R*np.sin(ang)]), np.full(n, t)); izz, _, _ = c.second_moments
ex = {"A": math.pi*(ro**2-(ro-t)**2), "I": math.pi*(ro**4-(ro-t)**4)/4}
print(f" tube rel A {c.material_area/ex['A']-1:.3e} I {izz/ex['I']-1:.3e} J {c.torsion_constant/(2*ex['I'])-1:.3e} bound {2*(math.pi/n)**2+(t/(2*R))**2:.3e}")
