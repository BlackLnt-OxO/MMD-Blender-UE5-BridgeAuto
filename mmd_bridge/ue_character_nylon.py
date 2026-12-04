"""Filtering and tangent-space relief for the Y3 nylon knit."""

import unreal as u

from .character_pbr import SURFACE_DEFAULTS, Y3_SHEER, Y3_TOE


KNIT = r"""
float angle = radians(Direction - 90.);
float s, c;
sincos(angle, s, c);
float2 p = mul(float2x2(c, -s, s, c), UV) * Count;
float arc = .083 * sin(6.2831853 * p.y);
float2 phase = float2(p.x + .57 * p.y + arc, p.x - .57 * p.y - arc + .5);
float2 signedDistance = frac(phase + .5) - .5;
float2 footprint = fwidth(phase);
float2 edge = clamp(.5 * footprint, .012, .46);
float2 thread = 1. - smoothstep(.105 - edge, .172 + edge, abs(signedDistance));
// Alternate the top yarn at a crossing. Offset and curve the stitches so the
// interstices are rounded diamonds, with a different slope on each strand.
float top = step(.5, frac(p.y + .18));
float2 dominance = lerp(float2(1., .76), float2(.76, 1.), top);
float2 relief = -thread * signedDistance * dominance * 7.8;
float visible = 1. - smoothstep(.61, 1.26, max(footprint.x, footprint.y));
float fiber = max(thread.x, thread.y);
float2 slope = float2(relief.x + relief.y, .57 * (relief.x - relief.y));
slope = mul(float2x2(c, s, -s, c), slope);
return float3(lerp(.45, fiber, visible), slope * visible);
"""


INTERLOCK = r"""
float s, c;
sincos(radians(Direction - 90.), s, c);
float2 p = mul(float2x2(c, -s, s, c), UV) * Count;
// A little wander between neighboring courses keeps the interstices rounded.
p += .034 * sin(float2(2.91, 2.28) * p.yx + sin(p * .091));
float2 stride = float2(1., 1.64);
float2 halfCell = p / stride;
float2 a = (frac(halfCell + .5) - .5) * stride;
float2 b = (frac(halfCell) - .5) * stride;
float2 fromPore = dot(a, a) < dot(b, b) ? a : b;
float2 f = abs(fromPore);
float stepEdge = .48 * f.x + .878 * f.y;
float radial = max(length(fromPore), .0001);
float pore = .73 * max(f.x, stepEdge) + .27 * radial;
float2 d = fwidth(p);
float footprint = max(d.x, 1.19 * d.y);
float edge = clamp(.40 * footprint, .008, .20);
float visible = 1. - smoothstep(.42, .98, footprint);
float yarn = smoothstep(.345 - edge, .443 + edge, pore);
float2 wallNormal = lerp(float2(.48, .878), float2(1., 0.), step(stepEdge, f.x)) * sign(fromPore);
wallNormal = .73 * wallNormal + .27 * fromPore / radial;
float2 slopes = wallNormal * (yarn * (1. - smoothstep(.445, .54, pore))) * .77;
slopes = mul(float2x2(c, s, -s, c), slopes);

// Bright fiber knots are sparse compared with the repeating interlock.
// Each pinprick follows the same UVs as the fabric.
float2 knot = floor((p - fromPore) * 1024. + .5);
float hash = frac(52.9829189 * frac(dot(knot, float2(.06711056, .00583715))));
float sparkleMask = 1. - smoothstep(.060, .165, length(fromPore - float2(.29, .29)));
float glint = step(.9974, hash) * sparkleMask * (1. - smoothstep(.30, .72, footprint));
return float4(lerp(.39, yarn, visible), slopes * visible, glint);
"""


RIB = r"""
float s, c;
sincos(radians(Direction - 90.), s, c);
float2 p = (mul(float2x2(c, -s, s, c), UV) * Count) * float2(.61, 1.23);
float2 width = fwidth(p);
float2 visible = 1. - smoothstep(.34, .95, width);
float wale = sin(p.x * 6.2831853);
float2 phase = float2(p.x, p.y + .13 * wale + .10 * sin(p.x * .089 + p.y * .033));
float2 thread = cos(phase * 6.2831853);
float2 slope = sin(phase * 6.2831853) * float2(.19, .59) * visible;
float relief = dot(float2(.15, .35), thread * visible);
// Low contrast, mottled fibers running through the darker fabric.
float mottle = sin(p.x * 1.99 + sin(p.y * 3.17)) * sin(p.y * 1.83) * .08;
slope = mul(float2x2(c, s, -s, c), slope);
return float3(.5 + relief + mottle * min(visible.x, visible.y), slope);
"""


def sample(m, uv, *, interlock=False, ribbed=False):
    defaults = (SURFACE_DEFAULTS[Y3_TOE] if ribbed else SURFACE_DEFAULTS[Y3_SHEER]
                if interlock else {'HosieryKnitScale': 1.65, 'HosieryKnitContrast': .88})
    factor = m.op('Multiply', m.constant(4.8), m.scalar('DetailTiling', 135.))
    scale = m.scalar('HosieryKnitScale', defaults['HosieryKnitScale'])
    if interlock or ribbed:
        scale = m.op('Max', m.constant(.35), scale)
    count = m.op('Divide', factor, scale)
    code, average, label = ((RIB, .50, 'Y3 · Reinforced toe ribs') if ribbed else
                            (INTERLOCK, .39, 'Y3 · Interlocking yarns') if interlock else
                            (KNIT, .45, 'Y3 · Filtered loops and yarn normals'))
    output_type = u.CustomMaterialOutputType.CMOT_FLOAT4 if interlock else u.CustomMaterialOutputType.CMOT_FLOAT3
    result = m.custom_expression(label, code, (
        ('UV', uv), ('Count', count), ('Direction', m.scalar('FabricDirection', 90.)),
    ), output_type)
    yarn = m.node('ComponentMask', r=True, g=False, b=False, a=False)
    m.connect(result, yarn, 'Input')
    strength = m.scalar('HosieryKnitContrast', defaults['HosieryKnitContrast'])
    delta = m.op('Multiply', m.op('Subtract', yarn, m.constant(average)), strength)
    slopes = m.node('ComponentMask', r=False, g=True, b=True, a=False)
    m.connect(result, slopes, 'Input')
    offset = m.op('Multiply', m.op('AppendVector', slopes, m.constant(0.)), strength)
    glint = None
    if interlock:
        glint = m.node('ComponentMask', r=False, g=False, b=False, a=True)
        m.connect(result, glint, 'Input')
        glint = m.op('Multiply', glint, strength)
    return delta, offset, glint
