/* Zinker 5-character SVG/IK cast engine (Zink, Plum, Boing, Pebble, Spark). */
(function (root) {
  'use strict';

  const INK = '#111318';
  const CREAM = '#FCFBF7';
  const R = Math.PI / 180;
  const TAU = 2 * Math.PI;
  const sin = Math.sin;
  const cos = Math.cos;

  const F = (n) => +n.toFixed(1);
  const P = (p) => F(p[0]) + ' ' + F(p[1]);
  const rot = (v, d) => {
    const c = cos(d * R);
    const s = sin(d * R);
    return [v[0] * c - v[1] * s, v[0] * s + v[1] * c];
  };
  const add = (a, b) => [a[0] + b[0], a[1] + b[1]];
  const lp = (p, u, k) => [p[0] + u[0] * k, p[1] + u[1] * k];
  const ln = (...p) => 'M' + p.map(P).join('L');
  const pg = (p) => ln(...p) + 'Z';
  const dot = (p) => `M${P(p)}h.01`;
  const I = (d, w, fill, col) => ({ d, w, fill, col });
  const RW = (raw) => ({ raw });

  /* two-bone IK: returns [joint, end]; pr picks the bend side */
  function ik(S, T, a, b, pr) {
    const dx = T[0] - S[0];
    const dy = T[1] - S[1];
    const d = Math.hypot(dx, dy) || 0.001;
    const m = Math.min(Math.max(d, Math.abs(a - b) + 1), a + b - 0.5);
    const an = Math.atan2(dy, dx);
    const A = Math.acos((a * a + m * m - b * b) / (2 * a * m));
    const E = [1, -1].map((s) => [S[0] + a * cos(an + s * A), S[1] + a * sin(an + s * A)]);
    const e = E[0][0] * pr[0] + E[0][1] * pr[1] > E[1][0] * pr[0] + E[1][1] * pr[1] ? E[0] : E[1];
    return [e, [S[0] + m * cos(an), S[1] + m * sin(an)]];
  }

  const CHARACTERS = {
    zink: { id: 'zink', name: 'Zink', role: 'Hero', scale: 1, rx: 58, ry: 58, color: '#FF6B35', lean: 3, stance: 1, eye: 1 },
    plum: { id: 'plum', name: 'Plum', role: 'Planner', scale: 1.22, rx: 50, ry: 64, color: '#2D9CDB', lean: 0, stance: 0.9, eye: 1 },
    boing: { id: 'boing', name: 'Boing', role: 'Hype Optimist', scale: 0.76, rx: 56, ry: 54, color: '#27AE60', lean: 7, stance: 0.95, eye: 1.18 },
    pebble: { id: 'pebble', name: 'Pebble', role: 'Slow-Blink Comic Foil', scale: 0.86, rx: 62, ry: 52, color: '#F2C94C', lean: 0, stance: 1.35, eye: 1 },
    spark: { id: 'spark', name: 'Spark', role: 'Clever Tinkerer', scale: 0.92, rx: 55, ry: 55, color: '#8B5CF6', lean: 2, stance: 1, eye: 1 }
  };

  /* m = [mouth type, half width, depth]; arch = happy-eye curve; lid = top-lid cover; slant = lid tilt */
  const EXPRESSIONS = {
    curious: { tilt: 7, gaze: [3, -2], lid: 0.1, m: ['smile', 13, 6], mx: 3 },
    joy: { tilt: 0, gaze: [0, 0], arch: 1, m: ['open', 15, 15] },
    wonder: { tilt: 0, gaze: [0, -2], es: 1.3, wide: 1, m: ['o', 8] },
    determined: { tilt: -3, gaze: [3, 0], lid: 0.12, slant: 0, m: ['smirk', 13] },
    oops: { tilt: -6, gaze: [-4, 3], es: 0.85, m: ['wave', 14] },
    kind: { tilt: 3, gaze: [0, 0], arch: 0.45, m: ['smile', 15, 10] },
    think: { tilt: -7, gaze: [5, -6], lid: 0.22, m: ['flat', 8], mx: 6 },
    sleepy: { tilt: 4, gaze: [0, 3], lid: 0.5, m: ['o', 4.5] }
  };

  /* local rig space: facing +x, origin = foot baseline centre, y up is negative */
  const POSES = {
    idle: (t, c) => ({ hip: [0, -137 + 2 * sin(t)], lean: 0, fL: [-15 * c.st, 0], fR: [15 * c.st, 0], hL: [-36, -118 + 3 * sin(t + 1)], hR: [36, -118 + 3 * sin(t + 2)] }),
    run: (t, c) => {
      const s = sin(t);
      const k = cos(t);
      const a = -124 - 10 * Math.abs(s);
      return { hip: [0, -131 + 5 * cos(2 * t)], lean: 14, fL: [38 * s, -22 * Math.max(0, k)], fR: [-38 * s, -22 * Math.max(0, -k)], hL: [-42 * s, a], hR: [42 * s, a] };
    },
    jump: (t, c, p) => {
      const L = 86 * sin(Math.PI * p);
      const m = L / 86;
      const y = -104 - L - 146 * m;
      return { hip: [0, -112 - L], lean: -4 * (1 - m), fL: [-14 - 8 * m, -L - 16 * m], fR: [14 + 8 * m, -L - 16 * m], hL: [-28 - 14 * m, y], hR: [28 + 14 * m, y] };
    },
    crouch: (t, c) => ({ hip: [0, -78 + 2 * sin(t)], lean: 12, fL: [-22 * c.st, 0], fR: [22 * c.st, 0], hL: [30, -72], hR: [46, -84] }),
    wave: (t, c) => ({ hip: [0, -137 + 1.5 * sin(t)], lean: -2, fL: [-17 * c.st, 0], fR: [17 * c.st, 0], hL: [-26, -112], hR: [46 + 16 * sin(2 * t), -262 + 5 * cos(2 * t)] }),
    think: (t, c) => ({ hip: [0, -137 + sin(t)], lean: 2, fL: [-15 * c.st, 0], fR: [15 * c.st, 0], hL: [22, -140], hR: 'chin' }),
    sit: (t, c) => ({ hip: [-8, -42 + sin(t)], lean: 3, fL: [70, -3], fR: [88, -3], hL: [28, -88], hR: [44, -94] }),
    point: (t, c) => ({ hip: [0, -137], lean: 4, fL: [-20 * c.st, 0], fR: [18 * c.st, 0], hL: [-24, -118], hR: [86 + 4 * sin(2 * t), -192 + 3 * sin(2 * t)] }),
    paddle: (t, c) => ({ hip: [-8, -46 + sin(t)], lean: 6, fL: [66, -9], fR: [84, -8], hL: [24 + 14 * sin(t), -118 + 6 * cos(t)], hR: [62 + 14 * sin(t), -72 + 8 * cos(t)] }),
    high_five: (t, c) => ({ hip: [0, -137], lean: -3, fL: [-17 * c.st, 0], fR: [17 * c.st, 0], hL: [-26, -116], hR: [50 + 3 * sin(2 * t), -272] }),
    hold_prop: (t, c) => ({ hip: [0, -137 + sin(t)], lean: 0, fL: [-15 * c.st, 0], fR: [15 * c.st, 0], hL: [-24, -112], hR: [40, -122] })
  };

  const POSE_ALIASES = {
    walk: 'run',
    dash: 'run',
    sprint: 'run',
    skid: 'crouch',
    stop: 'crouch',
    squat: 'crouch',
    hop: 'jump',
    leap: 'jump',
    bounce: 'jump',
    float: 'jump',
    cheer: 'wave',
    clap: 'wave',
    celebrate: 'high_five',
    highfive: 'high_five',
    ponder: 'think',
    cross_legged: 'sit',
    row: 'paddle',
    hold: 'hold_prop',
    reach: 'point'
  };

  const EXPR_ALIASES = {
    whoa: 'wonder',
    amazed: 'wonder',
    surprised: 'wonder',
    happy: 'joy',
    giggle: 'joy',
    excited: 'joy',
    celebrate: 'joy',
    confused: 'oops',
    uh_oh: 'oops',
    warm: 'kind',
    smile: 'kind',
    thinking: 'think',
    ponder: 'think',
    cozy: 'sleepy',
    calm: 'sleepy',
    slow_blink: 'sleepy',
    ready: 'determined',
    confident: 'determined'
  };

  function resolvePoseName(raw) {
    const k = String(raw || 'idle').trim().toLowerCase().replace(/[-\s]+/g, '_');
    if (POSES[k]) return k;
    return POSE_ALIASES[k] || 'idle';
  }

  function resolveExprName(raw) {
    const k = String(raw || 'kind').trim().toLowerCase().replace(/[-\s]+/g, '_');
    if (EXPRESSIONS[k]) return k;
    for (const alias in EXPR_ALIASES) {
      if (k.indexOf(alias) !== -1) return EXPR_ALIASES[alias];
    }
    return 'kind';
  }

  function face(c, ex, talkOpen, blink) {
    const es = c.eye * (ex.es || 1);
    const ew = 9.5 * es;
    const eh = 12 * es;
    const dx = c.rx * 0.37;
    const ey = c.ry * 0.08;
    const [gx, gy] = ex.gaze;
    const to = Math.min(1, Math.max(0, talkOpen || 0));
    const lid = Math.max(ex.lid || 0, c.id === 'pebble' && !ex.wide ? 0.4 : 0);
    const k = `fill="none" stroke="${INK}" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"`;
    let h = '';
    for (const s of [-1, 1]) {
      const cx = s * dx + gx;
      const cy = ey + gy;
      if (blink) {
        h += `<path d="M${F(cx - ew)} ${F(cy)}Q${F(cx)} ${F(cy + eh * 0.75)} ${F(cx + ew)} ${F(cy)}" ${k}/>`;
      } else if (ex.arch) {
        h += `<path d="M${F(cx - ew)} ${F(cy + 4)}Q${F(cx)} ${F(cy + 4 - eh * 1.5 * ex.arch)} ${F(cx + ew)} ${F(cy + 4)}" ${k}/>`;
      } else {
        h += `<ellipse cx="${F(cx)}" cy="${F(cy)}" rx="${F(ew)}" ry="${F(eh)}" fill="${INK}"/>`;
        if (lid > 0) {
          const y0 = cy - eh + 2 * eh * lid - 1;
          const sl = (ex.slant || 0) * s;
          h += `<path d="M${F(cx - ew - 3)} ${F(cy - eh - 4)}L${F(cx + ew + 3)} ${F(cy - eh - 4)}L${F(cx + ew + 3)} ${F(y0 - sl)}L${F(cx - ew - 3)} ${F(y0 + sl)}Z" fill="#FFFFFF"/>`;
        }
        h += `<circle cx="${F(cx + 3.2 * es)}" cy="${F(cy - eh * 0.38 + lid * eh * 1.3)}" r="${F(3.6 * es)}" fill="#FFFFFF"/><circle cx="${F(cx - 3.6 * es)}" cy="${F(cy + eh * 0.4)}" r="${F(1.7 * es)}" fill="#FFFFFF"/>`;
      }
    }
    const [mt, mw, mh] = ex.m;
    const my = c.ry * 0.5;
    const mx = (ex.mx || 0) + gx * 0.5;
    const x0 = F(mx - mw);
    const x1 = F(mx + mw);
    const Y = F(my);
    const fl = `fill="${INK}" stroke="${INK}" stroke-width="4" stroke-linejoin="round"`;
    if (to > 0.03) {
      h += `<ellipse cx="${F(mx)}" cy="${F(my + to * 5)}" rx="${F(Math.max(mw, 10) * (0.7 + 0.35 * to))}" ry="${F(2.5 + 15 * to)}" ${fl}/>`;
    } else if (mt === 'smile') {
      h += `<path d="M${x0} ${Y}Q${F(mx)} ${F(my + mh)} ${x1} ${Y}" ${k}/>`;
    } else if (mt === 'open') {
      h += `<path d="M${x0} ${Y}Q${F(mx)} ${F(my + 2)} ${x1} ${Y}Q${F(mx + mw * 0.75)} ${F(my + mh * 1.4)} ${F(mx)} ${F(my + mh * 1.5)}Q${F(mx - mw * 0.75)} ${F(my + mh * 1.4)} ${x0} ${Y}Z" ${fl}/>`;
    } else if (mt === 'o') {
      h += `<ellipse cx="${F(mx)}" cy="${Y}" rx="${mw}" ry="${F(mw * 1.15)}" ${fl}/>`;
    } else if (mt === 'flat') {
      h += `<path d="M${x0} ${Y}L${x1} ${Y}" ${k}/>`;
    } else if (mt === 'smirk') {
      h += `<path d="M${x0} ${F(my + 2)}Q${F(mx)} ${F(my + 4)} ${x1} ${F(my - 3)}" ${k}/>`;
    } else {
      h += `<path d="M${x0} ${Y}q${mw / 2} -6 ${mw} 0t${mw} 0" ${k}/>`;
    }
    return h;
  }

  function buildCharacterSVG(o = {}) {
    const c = CHARACTERS[String(o.character || 'zink').toLowerCase()] || CHARACTERS.zink;
    const C = c.color;
    const pn = resolvePoseName(o.pose);
    const ex = EXPRESSIONS[resolveExprName(o.expr)] || EXPRESSIONS.kind;
    const X = o.x ?? 540;
    const Y = o.y ?? 1180;
    const fc = o.facing === -1 ? -1 : 1;
    const p = (((o.phase || 0) % 1) + 1) % 1;
    const t = p * TAU;
    const sp = (o.showProp ?? o.show_prop) !== false;
    const pv = (o.propVariant ?? o.prop_variant) || 'default';
    const to = Math.min(1, Math.max(0, o.talkOpen ?? o.talk_open ?? 0));
    const amp = pn === 'run' ? 1.8 : pn === 'jump' ? 1.6 : 1;
    const q = POSES[pn](t, { st: c.stance }, p);
    const leanIn = o.leanDeg ?? o.lean_deg;
    const lean = leanIn != null ? leanIn : q.lean + c.lean;
    const hip = q.hip;
    const neck = add(hip, rot([0, -62], lean));
    const sh = add(neck, rot([0, 10], lean));
    const ha = lean * 0.5 + ex.tilt;
    const hc = add(neck, rot([0, 4 - c.ry], ha));
    const top = add(hc, rot([0, -c.ry], ha));
    const hp = (x, y) => add(hc, rot([x, y], ha));

    /* hands */
    let hL = q.hL;
    let hR = q.hR;
    let tuck = false;
    const isPl = c.id === 'plum' && sp;
    const isPe = c.id === 'pebble' && sp;
    if (isPe && pv === 'open') hR = add(hc, [c.rx + 26, 22]);
    if (hR === 'chin') hR = add(hc, rot([c.rx * 0.5, c.ry * 0.8], ha));
    if (isPl) {
      if (pn === 'idle' || pn === 'hold_prop') {
        hL = [28, -146];
      } else if (!['think', 'sit', 'crouch'].includes(pn)) {
        tuck = true;
        if (pn !== 'paddle') hL = add(hip, [10, -14]);
      }
    }
    const aL = ik(sh, hL, 44, 44, [-0.5, 1]);
    const aR = ik(sh, hR, 44, 44, [-0.5, 1]);
    const lL = ik(hip, q.fL, 70, 70, [1, -0.3]);
    const lR = ik(hip, q.fR, 70, 70, [1, -0.3]);

    /* squash and stretch (volume preserving) */
    const jm = pn === 'jump' ? sin(Math.PI * p) : 0;
    const by = (1 + 0.012 * sin(t)) * (1 + 0.1 * jm - 0.14 * Math.pow(1 - jm, 4) * (pn === 'jump' ? 1 : 0));
    const sx = (o.scaleX ?? o.scale_x ?? 1) / by;
    const sy = (o.scaleY ?? o.scale_y ?? 1) * by;
    const sc = c.scale;
    const W = (v) => [F(X + fc * sc * sx * v[0]), F(Y + sc * sy * v[1])];

    /* props, grouped by draw layer */
    const bt = [];
    const bk = [];
    const pr = [];
    const hw = [];
    const tail = (K, k, dy, len, w) =>
      I(
        `M${P(K)}C${P(add(K, [-len * 0.35, dy + 4 * amp * sin(t + k)]))} ${P(add(K, [-len * 0.7, dy - 6 * amp * sin(t + k + 1)]))} ${P(add(K, [-len, dy + 12 * amp * sin(t + k + 2)]))}`,
        w,
        0,
        C
      );

    if (c.id === 'zink' && sp) {
      const K = add(neck, rot([-18, 4], lean));
      bk.push(tail(K, 0, 2, 72, 14), tail(K, 1.5, 16, 56, 14));
      pr.push(I(`M${P(add(neck, rot([-25, -3], lean)))}Q${P(add(neck, rot([0, 17], lean)))} ${P(add(neck, rot([25, -3], lean)))}`, 16, 0, C));
    }
    if (isPl) {
      const ang = tuck ? 18 : -8;
      const ctr = tuck ? add(hip, rot([16, -4], lean)) : add(aL[1], [8, -20]);
      const at = (v) => add(ctr, rot(v, ang));
      (tuck ? bt : pr).push(
        I(pg([[-19, -25], [19, -25], [19, 25], [-19, 25]].map(at)), 5, C),
        RW(
          `<path d="M${P(at([12, -20]))}L${P(at([12, 20]))}" stroke="#fff" stroke-width="3" stroke-linecap="round"/><path d="${pg([[-9, -14], [7, -14], [7, -2], [-9, -2]].map(at))}" fill="#fff"/>`
        )
      );
    }
    if (isPe) {
      const h = aR[1];
      if (pv === 'boat') {
        const rim = Math.max(q.fL[1], q.fR[1]) - 6;
        const cx = hip[0] + 20;
        bt.push(I(`M${P([cx - 92, rim])}A92 38 0 0 0 ${P([cx + 92, rim])}Z`, 5, C), I(ln([cx, rim + 38], [cx, rim + 50]), 6));
      } else if (pv === 'open') {
        const B = hp(c.rx + 26, -c.ry - 14);
        const Rr = 82;
        const ap = add(B, [0, -46]);
        pr.push(I(ln(h, B), 6));
        hw.push(
          I(
            `M${P([B[0] - Rr, B[1]])}A${Rr} 46 0 0 1 ${P([B[0] + Rr, B[1]])}` +
              [0, 1, 2].map((i) => `A${Rr / 3} 9 0 0 1 ${P([B[0] + Rr - ((i + 1) * 2 * Rr) / 3, B[1]])}`).join('') +
              'Z',
            5,
            C
          ),
          RW(
            `<path d="M${P(ap)}L${P(add(B, [-Rr * 0.55, 5]))}M${P(ap)}L${P(add(B, [Rr * 0.55, 5]))}" stroke="${INK}" stroke-width="3" stroke-linecap="round" fill="none"/>`
          ),
          I(ln(ap, add(ap, [0, -9])), 6)
        );
      } else {
        const at = (v) => add(h, rot(v, 8));
        pr.push(
          I(ln(at([0, -6]), at([0, 114])), 6),
          I(pg([[0, 10], [12, 36], [11, 76], [0, 108], [-11, 76], [-12, 36]].map(at)), 5, C),
          I(`M${P(at([0, -6]))}Q${P(at([0, -22]))} ${P(at([11, -21]))}`, 6)
        );
      }
    }
    if (c.id === 'boing' && sp) {
      const T = (x, y) => hp(x, -c.ry + y);
      hw.push(
        I(pg([[-30, -8], [30, -8], [0, -44]].map((v) => T(...v))), 5, C),
        RW(`<path d="M${P(T(0, -42))}L${P(T(0, -8))}" stroke="#fff" stroke-width="3" stroke-linecap="round"/>`),
        I(pg([[-44, -8], [44, -8], [32, 8], [-32, 8]].map((v) => T(...v))), 5, C)
      );
    }
    if (c.id === 'spark') {
      if (sp) {
        const xe = c.rx * 0.815;
        const yb = -c.ry * 0.58;
        const E = hp(-xe, yb);
        bk.push(tail(E, 0, 0, 40, 10), tail(E, 1.7, 10, 30, 10));
        hw.push(I(`M${P(hp(-xe, yb))}Q${P(hp(0, yb + 10))} ${P(hp(xe, yb))}`, 14, 0, C));
      }
      for (const s of [-1, 1]) {
        const b = hp(s * c.rx * 0.54, -c.ry * 0.84);
        const an = ha + s * 14 + 11 * amp * sin(t - 0.9 + (s > 0 ? 0.5 : 0));
        const pts = [];
        for (let i = 0; i <= 26; i++) {
          const u = i / 26;
          pts.push(add(b, rot([5 * sin(u * TAU * 2.5) * (1 - 0.25 * u), -(u * 38 + 3.5 * cos(u * TAU * 2.5) - 3.5)], an)));
        }
        hw.push(I('M' + pts.map(P).join('L'), 4), I(dot(pts[26]), 10));
      }
    }
    if (pn === 'paddle') {
      const a0 = aL[1];
      const b0 = aR[1];
      const n = Math.hypot(b0[0] - a0[0], b0[1] - a0[1]) || 1;
      const u = [(b0[0] - a0[0]) / n, (b0[1] - a0[1]) / n];
      const nv = [-u[1], u[0]];
      const a = lp(a0, u, -50);
      const b = lp(b0, u, 58);
      const w1 = lp(b, nv, 12);
      const w2 = lp(b, nv, -12);
      pr.push(I(ln(a, b), 9, 0, '#FFFFFF'), I(pg([w1, lp(w1, u, 34), lp(w2, u, 34), w2]), 5, '#FFFFFF'));
    }

    /* body */
    const mid = [(hip[0] + neck[0]) / 2, (hip[1] + neck[1]) / 2];
    const legs = [lL, lR].flatMap((l) => [I(ln(hip, l[0], l[1]), 10), I(ln(l[1], add(l[1], [9.5, pn === 'run' ? -2 : 0])), 9)]);
    const torso = I(`M${P(hip)}Q${P(add(mid, rot([-3 - lean * 0.3, 0], lean)))} ${P(neck)}`, 10);
    const arms = [aL, aR].flatMap((a) => [I(ln(sh, a[0], a[1]), 9), I(dot(a[1]), 15)]);
    const co = cos(ha * R);
    const si = sin(ha * R);
    const e0 = P([hc[0] - c.rx * co, hc[1] - c.rx * si]);
    const e1 = P([hc[0] + c.rx * co, hc[1] + c.rx * si]);
    const head = I(`M${e0}A${c.rx} ${c.ry} ${F(ha)} 1 0 ${e1}A${c.rx} ${c.ry} ${F(ha)} 1 0 ${e0}Z`, 6, '#FFFFFF');
    const fx = RW(`<g transform="translate(${P(hc)}) rotate(${F(ha)})">${face(c, ex, to, !!o.blink)}</g>`);
    const think = pn === 'think';
    const L = [...bt, ...bk, ...legs, torso, ...pr, ...(think ? [] : arms), head, fx, ...(think ? arms : []), ...hw];
    const halo = L.filter((i) => i.d)
      .map((i) => `<path d="${i.d}" fill="${i.fill ? CREAM : 'none'}" stroke="${CREAM}" stroke-width="${i.w + 10}" stroke-linecap="round" stroke-linejoin="round"/>`)
      .join('');
    const ink = L.map(
      (i) =>
        i.raw ||
        `<path d="${i.d}" fill="${i.fill || 'none'}" stroke="${INK}" stroke-width="${i.w}" stroke-linecap="round" stroke-linejoin="round"/>` +
          (i.col ? `<path d="${i.d}" fill="none" stroke="${i.col}" stroke-width="${i.w - 5}" stroke-linecap="round" stroke-linejoin="round"/>` : '')
    ).join('');
    const svg = `<g id="zinker-${c.id}" transform="translate(${F(X)} ${F(Y)}) scale(${+(fc * sc * sx).toFixed(4)} ${+(sc * sy).toFixed(4)})"><g>${halo}</g><g>${ink}</g></g>`;
    return {
      svg,
      anchors: {
        hip: W(hip),
        neck: W(neck),
        headCenter: W(hc),
        headTop: W(top),
        handL: W(aL[1]),
        handR: W(aR[1]),
        footL: W(lL[1]),
        footR: W(lR[1])
      }
    };
  }

  const wrapSVG = (inner, w = 1080, h = 1920) =>
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}">${inner}</svg>`;

  root.ZinkerCast = { CHARACTERS, POSES, EXPRESSIONS, buildCharacterSVG, wrapSVG };
})(typeof window !== 'undefined' ? window : globalThis);
