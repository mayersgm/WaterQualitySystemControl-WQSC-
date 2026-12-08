"""
Parametric screw lid for a 2-3 gallon glass jar (143 mm lid, single continuous thread).
2026-12-08: 142 -> 143 mm. The first printed lid (PETG) was a bit tight, so CLEARANCE
went 0.6 -> 1.1: every lid thread diameter is 1 mm larger.
Outputs: STEP (opens in Fusion 360) + STL for the lid, a quick-fit test ring, a TPU gasket,
and a 1:1 PDF/SVG cutting template for a silicone-sheet gasket.
The lid top carries a 1/4" push-fit bulkhead union (refill inlet, same John Guest-style
bulkhead as the enclosures: dia-16 hole, dia-24 nuts) on a thickened pad, and a 1 mm
pin hole on the opposite side so air escapes while the jar refills.
All dimensions in mm. Change the values in PARAMETERS and re-run to adjust.
"""
import math
import os
import cadquery as cq

os.chdir(os.path.dirname(os.path.abspath(__file__)))  # outputs go next to this script

# ---------------- PARAMETERS ----------------
JAR_THREAD_OD   = 139.5   # measured outer diameter across the jar's thread crests
PITCH           = 4.23    # thread pitch (6 threads/inch, standard for large "400" finish jars) - VERIFY
CLEARANCE       = 1.1     # radial clearance between jar thread crest and lid thread root (was 0.6: printed lid too tight)
LID_NAME        = "jar_lid_143mm"   # output file prefix
THREAD_DEPTH    = 1.5     # how far the lid thread sticks inward
THREAD_BASE_W   = 3.0     # thread width at the lid wall (must be < PITCH)
THREAD_TIP_W    = 1.0     # thread width at its tip
THREAD_TURNS    = 1.75    # length of the lid thread in turns

LID_DEPTH       = 20.0    # overall lid height (your measurement)
TOP_THICK       = 2.4     # thickness of the flat top
WALL            = 2.6     # skirt wall thickness outside the thread root
GRIP_RIBS       = 72      # number of grip ridges on the outside
GRIP_DEPTH      = 0.8     # ridge height
GASKET_SPACE    = 2.5     # gap between underside of top and start of thread (room for a gasket)
MOUTH_CHAMFER   = 1.0     # lead-in chamfer at the open edge

# refill inlet: 1/4" push-fit bulkhead union through the top (** typical size, not measured **)
INLET_HOLE_D    = 16.0    # bulkhead thread clearance hole (body ~15.9)
INLET_R         = 0.0     # inlet centre distance from lid axis (0 = centred); nut (dia 24) must clear the jar mouth
INLET_PAD_D     = 32.0    # flat reinforcing pad under the top, around the inlet (nut seats on it)
INLET_PAD_T     = 1.6     # extra thickness of the pad (top + pad = clamp thickness); 0 = no pad
VENT_D          = 1.0     # air-escape pin hole, opposite the inlet (drill out to size after printing)
VENT_R          = 35.0

GASKET_T        = 2.0
GASKET_ID       = 124.0   # set just inside the jar's inner lip diameter
# --------------------------------------------

R_ROOT = JAR_THREAD_OD / 2 + CLEARANCE          # lid thread root (bore) radius
R_OUT  = R_ROOT + WALL                          # outer radius (before ribs)


def grip_profile(r_base, depth, n, pts_per_rib=12):
    """Closed wavy outline for the knurled outside."""
    pts = []
    total = n * pts_per_rib
    for i in range(total):
        a = 2 * math.pi * i / total
        r = r_base + depth * 0.5 * (1 + math.cos(n * a))
        pts.append((r * math.cos(a), r * math.sin(a)))
    return pts


def make_thread(z_start, turns):
    """Internal trapezoidal thread swept along a helix, attached to the bore wall."""
    height = PITCH * turns
    helix = cq.Wire.makeHelix(pitch=PITCH, height=height, radius=R_ROOT)
    r0 = R_ROOT + 0.3  # sink slightly into the wall so it fuses
    r1 = R_ROOT - THREAD_DEPTH
    profile = (
        cq.Workplane("XZ")
        .polyline([(r0, -THREAD_BASE_W / 2), (r0, THREAD_BASE_W / 2),
                   (r1, THREAD_TIP_W / 2), (r1, -THREAD_TIP_W / 2)])
        .close()
    )
    thread = profile.sweep(cq.Workplane().add(helix), isFrenet=True)
    return thread.translate((0, 0, z_start))


def make_lid(depth, with_top=True):
    body = (cq.Workplane("XY")
            .polyline(grip_profile(R_OUT, GRIP_DEPTH, GRIP_RIBS)).close()
            .extrude(depth))
    bore_h = depth - TOP_THICK if with_top else depth
    bore = cq.Workplane("XY").circle(R_ROOT).extrude(bore_h)
    body = body.cut(bore)
    # lead-in chamfer at the mouth (z = 0 is the open edge)
    cham = (cq.Workplane("XZ")
            .polyline([(R_ROOT - 0.01, 0), (R_ROOT + MOUTH_CHAMFER, 0), (R_ROOT - 0.01, MOUTH_CHAMFER)])
            .close().revolve(360, (0, 0, 0), (0, 1, 0)))
    body = body.cut(cham)

    # thread placed so its top end sits GASKET_SPACE below the underside of the top
    top_inner = depth - TOP_THICK if with_top else depth
    thread_h = PITCH * THREAD_TURNS
    z_start = top_inner - GASKET_SPACE - thread_h - THREAD_BASE_W / 2
    z_start = max(z_start, MOUTH_CHAMFER + THREAD_BASE_W / 2)
    turns = THREAD_TURNS
    if not with_top:  # test ring: fit as many turns as the ring allows
        turns = (depth - 2 * (MOUTH_CHAMFER + THREAD_BASE_W / 2)) / PITCH
    thread = make_thread(z_start, turns)
    body = body.union(thread)
    if with_top:
        body = add_inlet_and_vent(body, depth)
    return body


def add_inlet_and_vent(body, depth):
    """Bulkhead inlet (INLET_R from the axis, +X) with its pad under the top, and the vent pin hole (-X side)."""
    top_inner = depth - TOP_THICK
    if INLET_PAD_T > 0:
        pad = (cq.Workplane("XY").workplane(offset=top_inner - INLET_PAD_T)
               .center(INLET_R, 0).circle(INLET_PAD_D / 2).extrude(INLET_PAD_T + 0.01))
        body = body.union(pad)
    z0 = top_inner - INLET_PAD_T - 1
    h = TOP_THICK + INLET_PAD_T + 2
    inlet = cq.Workplane("XY").workplane(offset=z0).center(INLET_R, 0).circle(INLET_HOLE_D / 2).extrude(h)
    vent = cq.Workplane("XY").workplane(offset=z0).center(-VENT_R, 0).circle(VENT_D / 2).extrude(h)
    return body.cut(inlet).cut(vent)


def gasket_template(path_base):
    """1:1 printable cutting template for a silicone-sheet gasket (US Letter, fits A4 too)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Circle

    W, H = 215.9, 279.4                       # US Letter, mm
    r_out, r_in = R_ROOT - 0.4, GASKET_ID / 2
    cx, cy = W / 2, 150.0
    fig = plt.figure(figsize=(W / 25.4, H / 25.4))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.set_aspect("equal")
    ax.axis("off")
    lw = 0.4
    ax.add_patch(Circle((cx, cy), r_out, fill=False, lw=lw, color="k"))
    ax.add_patch(Circle((cx, cy), r_in, fill=False, lw=lw, color="k", ls=(0, (6, 3))))
    ax.plot([cx - 6, cx + 6], [cy, cy], "k", lw=0.3)            # centre mark
    ax.plot([cx, cx], [cy - 6, cy + 6], "k", lw=0.3)
    ax.text(cx, cy + 25, "OUTER cut  dia %.1f mm (solid)" % (2 * r_out), ha="center", fontsize=9)
    ax.text(cx, cy + 18, "INNER cut  dia %.1f mm (dashed)" % (2 * r_in), ha="center", fontsize=9)
    ax.text(cx, cy - 20, "ring width %.1f mm" % (r_out - r_in), ha="center", fontsize=8)
    ax.text(W / 2, H - 15, "143 mm jar lid - silicone gasket cutting template (1:1)",
            ha="center", fontsize=11, weight="bold")
    ax.text(W / 2, H - 22, "Print at 100% / Actual size (no 'fit to page'). Check the scale bars before cutting.",
            ha="center", fontsize=8)
    ax.text(W / 2, H - 27.5, "Sheet: food-grade silicone, 1/16\" (1.6 mm) or 2 mm, 40-60A. Cut the inner circle first.",
            ha="center", fontsize=8)
    # scale bars: 100 mm and 3 in
    x0, y0 = 20.0, 40.0
    for length, label, y in ((100.0, "100 mm", y0), (76.2, "3 in", y0 - 14)):
        ax.plot([x0, x0 + length], [y, y], "k", lw=0.6)
        for x in (x0, x0 + length):
            ax.plot([x, x], [y - 2, y + 2], "k", lw=0.6)
        ax.text(x0 + length + 4, y - 1.2, label, fontsize=8)
    fig.savefig(path_base + ".pdf")
    fig.savefig(path_base + ".svg")
    plt.close(fig)


def flip_for_print(wp, depth):
    """Put the flat top on the build plate."""
    return wp.rotate((0, 0, 0), (1, 0, 0), 180).translate((0, 0, depth))


if __name__ == "__main__":
    lid = make_lid(LID_DEPTH, with_top=True)
    lid_print = flip_for_print(lid, LID_DEPTH)
    cq.exporters.export(lid_print, LID_NAME + ".step")
    cq.exporters.export(lid_print, LID_NAME + ".stl", tolerance=0.02, angularTolerance=0.1)

    ring_h = 12.0
    ring = make_lid(ring_h, with_top=False)
    cq.exporters.export(ring, LID_NAME + "_TEST_RING.stl", tolerance=0.02, angularTolerance=0.1)

    gasket = (cq.Workplane("XY").circle(R_ROOT - 0.4).circle(GASKET_ID / 2).extrude(GASKET_T))
    cq.exporters.export(gasket, LID_NAME + "_gasket_TPU.step")
    cq.exporters.export(gasket, LID_NAME + "_gasket_TPU.stl", tolerance=0.02, angularTolerance=0.1)
    gasket_template(LID_NAME + "_gasket_TEMPLATE")

    bb = lid.val().BoundingBox()
    print("lid valid:", lid.val().isValid(), "volume cm3: %.1f" % (lid.val().Volume() / 1000))
    print("lid OD: %.1f  height: %.1f" % (bb.xlen, bb.zlen))
    print("ring valid:", ring.val().isValid())
    print("inlet: dia %.1f at r %.1f, clamp thickness %.1f; nut reaches r %.1f (gasket ID r %.1f)" % (
        INLET_HOLE_D, INLET_R, TOP_THICK + INLET_PAD_T, INLET_R + 12.0, GASKET_ID / 2))
    print("vent: dia %.1f at r %.1f" % (VENT_D, VENT_R))
    print("bore (thread root) dia: %.2f  thread tip dia: %.2f" % (2 * R_ROOT, 2 * (R_ROOT - THREAD_DEPTH)))
