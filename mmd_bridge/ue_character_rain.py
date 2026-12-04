"""UE material expressions for attached beads, runoff and a thin residual film."""

import unreal as u


RAIN_FIELD = r"""
struct Rain
{
    float Hash(float2 cell)
    {
        float3 p = frac(float3(cell.xyx) * .1031);
        p += dot(p, p.yzx + 33.33);
        return frac((p.x + p.y) * p.z);
    }

    float Noise(float2 p)
    {
        float2 i = floor(p);
        float2 f = smoothstep(0., 1., frac(p));
        return lerp(lerp(Hash(i), Hash(i + float2(1, 0)), f.x),
                    lerp(Hash(i + float2(0, 1)), Hash(i + 1.), f.x), f.y);
    }

    float3 Beads(float2 p, float span, float density, float radiusMin, float radiusMax,
                 float clock, float speed, float stop, float salt)
    {
        float2 grid = p / span;
        float2 cell = floor(grid);
        float seed = Hash(cell + salt);
        float phase = clock * speed * lerp(.20, .57, Hash(cell + salt + 21.)) + seed;
        float birth = max(0., stop) * speed * lerp(.20, .57, Hash(cell + salt + 21.));
        float survives = stop < 0. || floor(phase) == floor(phase - birth);
        float alive = smoothstep(.04, .25, frac(phase)) * (1. - smoothstep(.72, .98, frac(phase)));
        float2 centre = lerp(.25, .75, float2(Hash(cell + salt + 8.), Hash(cell + salt + 17.)));
        float2 offset = (frac(grid) - centre) * span;
        float radius = lerp(radiusMin, radiusMax, Hash(cell + salt + 52.));
        float r = length(offset * float2(1., lerp(.68, 1.12, seed))) / radius;
        float aa = clamp(.45 * fwidth(r), .06, .58);
        float coverage = (1. - smoothstep(1.-aa, 1.+aa, r)) * alive * survives;
        coverage *= smoothstep(seed, seed + .12, density);
        float crown = saturate(1. - r*r);
        float2 crescent = offset / radius + float2(.29, .38);
        float glint = 1. - smoothstep(.20, .69 + .20 * aa, length(crescent * float2(.82, 1.13)));
        return float3(coverage, coverage * crown, coverage * glint);
    }

    float3 Stream(float2 p, float width, float span, float density, float clock,
                  float speed, float stop, float salt)
    {
        float lane = floor(p.x / width);
        float stagger = Hash(float2(lane, salt)) * span;
        float2 grid = float2(p.x / width, (p.y + stagger) / span);
        float2 cell = floor(grid);
        float2 uv = frac(grid);
        float seed = Hash(cell + salt);
        float rate = lerp(.26, .62, Hash(cell + salt + 1.));
        float phase = clock * speed * rate + Hash(cell + salt + 2.);
        float age = frac(phase);
        float survives = stop < 0. || floor(phase) == floor(phase - stop * speed * rate);
        float active = smoothstep(.025, .16, age) * (1. - smoothstep(.83, .995, age));
        float head = lerp(.24, .87, pow(age, 1.35));
        float body = lerp(.10, .47, Hash(cell + salt + 9.)) * smoothstep(.03, .53, age);
        float behind = (head - uv.y) * span;
        float progress = saturate(behind / max(body * span, .04));
        float bend = sin(2.1 * behind + 18. * seed) * .073 + sin(.85 * behind - 9. * seed) * .061;
        float center = lerp(.22, .78, Hash(cell + salt + 4.));
        float side = (uv.x - center) * width - bend * smoothstep(0., .27, progress);
        float x = abs(side);
        float radius = lerp(.046, .090, Hash(cell + salt + 5.));
        float cap = pow(saturate(1. - abs(behind) / (3.4 * radius)), 1.1);
        float rib = lerp(.46, 1., smoothstep(.20, .75, Noise(float2(3.7 * behind, seed * 10.))));
        float halfWidth = radius * (1.14 * cap + rib * (1. - progress) * .67);
        float filter = clamp(fwidth(x) * .50, .012, .064);
        float tail = smoothstep(-radius, radius * .25, behind)
                   * (1. - smoothstep(body * span * .68, body * span + .04, behind));
        float profile = (1. - smoothstep(halfWidth - filter, halfWidth + filter, x)) * max(tail, cap);
        profile *= active * survives * smoothstep(seed, seed + .16, density);
        float edge = abs(side + .32 * halfWidth);
        float glint = (1. - smoothstep(.018, .021 + .35 * halfWidth + filter, edge)) * lerp(rib * .72, 1., cap);
        return float3(profile, profile * (.32 + .68 * cap) * saturate(1. - x/max(halfWidth + filter, .02)),
                      profile * glint);
    }

    float4 Project(float2 p, float clock, float speed, float stop, float beads, float streaks, float film)
    {
        float age = max(stop, 0.);
        float fading = 1. - smoothstep(.15, 3.45, age);
        float coarse = .61 * Noise(p * .19 + float2(3.6, 8.8)) + .39 * Noise(p * .44 - 9.2);
        float patches = smoothstep(.35, .77, coarse);
        float coat = film * (.06 + .84 * patches) * (1. - smoothstep(.65, 5.8, age));
        float3 mist = Beads(p, .280, beads * (.80 + .19 * patches), .028, .061, clock, speed * .63, stop, 8.);
        float3 small = Beads(p + .43, .6, beads * (.63 + .26 * patches), .036, .078, clock, speed, stop, 12.);
        float3 held = Beads(p + 1.84, 1.63, beads * .44, .062, .123, clock, speed * .63, stop, 29.);
        float3 shortFlow = Stream(p + float2(9.1, 1.4), 1.43, 9.6, streaks * .82, clock, speed, stop, 39.);
        float3 longFlow = Stream(p - float2(3.7, 6.1), 2.78, 18.8, streaks * .69, clock, speed * .82, stop, 51.);
        float drop = max(mist.x, max(small.x, held.x)) * fading;
        float run = max(shortFlow.x, longFlow.x) * fading;
        float height = (.011*mist.y + .020*small.y + .040*held.y + .029*shortFlow.y + .045*longFlow.y) * fading;
        height += .006 * coat * Noise(p * 1.42);
        float specks = max(mist.z, max(small.z, held.z));
        float glint = max(specks, max(shortFlow.z, longFlow.z)) * fading;
        return float4(height, coat, max(drop, run), glint);
    }
};
Rain wet;
float3 weights = pow(max(abs(RestNormal), .001), 7.);
weights /= max(dot(weights, 1.), .001);
float3 p = RestPosition / max(Scale, .01);
float stop = StopAge >= 0. ? StopAge : (StopAt >= 0. && Clock >= StopAt ? Clock - StopAt : -1.);
float4 xz = wet.Project(float2(p.x, -p.z), Clock, Speed, stop, Beads, Streaks, Film);
float4 yz = wet.Project(float2(p.y + 24.7, -p.z + 9.2), Clock, Speed, stop, Beads, Streaks, Film);
float4 xy = wet.Project(p.xy + float2(-11.4, 22.5), Clock, Speed, stop, Beads, .27 * Streaks, Film);
return weights.y * xz + weights.x * yz + weights.z * xy;
"""


SURFACE_GRADIENT = r"""
float3 n = normalize(SkinNormal);
float3 dx = ddx(Position);
float3 dy = ddy(Position);
float3 gx = cross(dy, n);
float3 gy = cross(n, dx);
float determinant = dot(dx, gx);
float3 slope = (ddx(Height) * gx + ddy(Height) * gy) * sign(determinant)
             / max(abs(determinant), .00001);
return normalize(n - slope);
"""


def _pixel_interpolation(m, expression):
    interpolator = m.node('VertexInterpolator')
    m.connect(expression, interpolator, 'Input')
    return interpolator


def field(m, mask, f0):
    """Return the physical film terms and the toon highlight mask."""
    from .character_pbr import RAIN_PARAMETERS

    params = {name: m.scalar(name, definition[2]) for name, definition in RAIN_PARAMETERS.items()}
    clock = m.node('If', equals_threshold=0.)
    for name, value in (('A', params['RainTime']), ('B', m.constant(0)),
                        ('AGreaterThanB', params['RainTime']), ('AEqualsB', params['RainTime']),
                        ('ALessThanB', m.node('Time'))):
        m.connect(value, clock, name)
    rainfall = m.custom_expression('W5 · Rest-space water film, beads and rivulets', RAIN_FIELD, (
        ('RestPosition', _pixel_interpolation(m, m.node('PreSkinnedPosition'))),
        ('RestNormal', _pixel_interpolation(m, m.node('PreSkinnedNormal'))),
        ('Clock', clock), ('Speed', params['RainSpeed']),
        ('StopAt', params['RainStopAt']), ('StopAge', params['RainStopAge']),
        ('Scale', params['RainScale']), ('Beads', params['RainBeads']),
        ('Streaks', params['RainStreaks']), ('Film', params['RainFilm']),
    ), u.CustomMaterialOutputType.CMOT_FLOAT4)
    strength = m.op('Saturate', m.op('Multiply', mask, m.scalar('WetAmount', .88)))
    channels = []
    for channel in 'rgba':
        node = m.node('ComponentMask', **{name: name == channel for name in 'rgba'})
        m.connect(rainfall, node, 'Input')
        channels.append(node)
    height, film, drops, glint = channels
    coverage = m.op('Add', film, m.op('Multiply', drops, m.op('OneMinus', film)))
    roughness = m.op('Add', m.scalar('WetRoughness', .105),
                     m.op('Multiply', m.constant(.085), m.op('OneMinus', drops)))
    layer = (m.op('Multiply', height, strength), roughness, m.op('Multiply', coverage, strength), f0)
    grazing = m.node('Fresnel', exponent=2.4, base_reflect_fraction=.8)
    gleam = m.op('Multiply', m.op('Multiply', glint, strength),
                 m.op('Multiply', params['RainGlint'], grazing))
    return layer, drops, gleam


def coat_normal(m, skin_normal, height):
    position = m.node('WorldPosition', world_position_shader_offset=u.WorldPositionIncludedOffsets.WPT_CAMERA_RELATIVE)
    return m.custom_expression('W5 · Water surface gradient', SURFACE_GRADIENT,
                               (('SkinNormal', skin_normal), ('Position', position), ('Height', height)),
                               u.CustomMaterialOutputType.CMOT_FLOAT3)
