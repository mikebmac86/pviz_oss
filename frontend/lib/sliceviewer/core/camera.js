// SPDX-License-Identifier: AGPL-3.0-only
// core/camera.js - an orbit camera looking at the origin, perspective projection, and picking. Pure maths.
//
// Camera position: distance `dist` from the origin at angles yaw (around the vertical axis) and pitch (up/down).
// Projection writes screen coordinates into reusable typed arrays, so a frame allocates nothing.

const NEAR = 1;
const MAX_PITCH = Math.PI / 2 - 0.02;

export function makeCamera(over = {}) {
  return { yaw: 0.7, pitch: 0.35, dist: 560, fov: (50 * Math.PI) / 180, panX: 0, panY: 0, ...over };
}

export function clampCamera(cam, minDist = 20, maxDist = 20000) {
  cam.pitch = Math.max(-MAX_PITCH, Math.min(MAX_PITCH, cam.pitch));
  cam.dist = Math.max(minDist, Math.min(maxDist, cam.dist));
  return cam;
}

/** Fit a sphere of `radius` into a viewport of w x h. */
export function fitDistance(radius, fov, w, h) {
  const tanHalf = Math.tan(fov / 2);
  const aspectFix = w < h ? h / w : 1;
  return (Math.max(radius, 40) * 1.25 * aspectFix) / tanHalf;
}

/**
 * Fit a line layout (a path) into a viewport: the distance at which a line of half-length `halfLength` with rings of
 * radius `ring` around it fills the width, and still fits the height. The camera looks at the middle of the line.
 */
export function fitLineDistance(halfLength, ring, fov, w, h) {
  const tanHalf = Math.tan(fov / 2);
  const forWidth = (halfLength * 1.18 + 40) / (tanHalf * (w / h));
  const forHeight = ((ring + 60) * 1.3) / tanHalf;
  return Math.max(forWidth, forHeight, 120);
}

export function cameraFrame(cam) {
  const cp = Math.cos(cam.pitch);
  const sp = Math.sin(cam.pitch);
  const cy = Math.cos(cam.yaw);
  const sy = Math.sin(cam.yaw);
  const px = cam.dist * cp * sy;
  const py = cam.dist * sp;
  const pz = cam.dist * cp * cy;
  const fx = -cp * sy;
  const fy = -sp;
  const fz = -cp * cy;
  // right = normalize(cross(forward, worldUp)) = (-fz, 0, fx) / length
  let rx = -fz;
  let rz = fx;
  const rl = Math.hypot(rx, rz) || 1;
  rx /= rl;
  rz /= rl;
  // up = cross(right, forward)
  const ux = -rz * fy;
  const uy = rz * fx - rx * fz;
  const uz = rx * fy;
  return { px, py, pz, fx, fy, fz, rx, ry: 0, rz, ux, uy, uz };
}

export function makeProjection(n) {
  return { x: new Float32Array(n), y: new Float32Array(n), z: new Float32Array(n), s: new Float32Array(n), v: new Uint8Array(n) };
}

/** Project n points (x,y,z triples in `pos`) into `out`. out.z is the distance along the view direction. */
export function project(pos, n, cam, w, h, out) {
  const F = cameraFrame(cam);
  const focal = h / 2 / Math.tan(cam.fov / 2);
  for (let i = 0; i < n; i++) {
    const dx = pos[i * 3] - F.px;
    const dy = pos[i * 3 + 1] - F.py;
    const dz = pos[i * 3 + 2] - F.pz;
    const vz = dx * F.fx + dy * F.fy + dz * F.fz;
    if (vz < NEAR) {
      out.v[i] = 0;
      continue;
    }
    const vx = dx * F.rx + dy * F.ry + dz * F.rz;
    const vy = dx * F.ux + dy * F.uy + dz * F.uz;
    const s = focal / vz;
    out.x[i] = w / 2 + cam.panX + vx * s;
    out.y[i] = h / 2 + cam.panY - vy * s;
    out.z[i] = vz;
    out.s[i] = s;
    out.v[i] = 1;
  }
  return out;
}

/**
 * The point [x, z] of the floor (the plane y = 0) under the screen point (mx, my), or null when the ray does not reach
 * it (looking level or up). The inverse of `project` for points on the floor.
 */
export function groundPoint(cam, w, h, mx, my) {
  const F = cameraFrame(cam);
  const focal = h / 2 / Math.tan(cam.fov / 2);
  const sx = (mx - w / 2 - cam.panX) / focal;
  const sy = -(my - h / 2 - cam.panY) / focal;
  const dx = F.fx + sx * F.rx + sy * F.ux;
  const dy = F.fy + sy * F.uy; // the camera's right vector is horizontal
  const dz = F.fz + sx * F.rz + sy * F.uz;
  if (dy > -1e-4) return null;
  const t = -F.py / dy;
  if (t <= 0) return null;
  return [F.px + dx * t, F.pz + dz * t];
}

/**
 * The front-most visible node under the point (mx, my), or -1. `radii` are world-space radii;
 * `visible` (optional) is a Uint8Array of nodes currently drawn.
 */
export function pick(proj, n, mx, my, radii, visible = null, slack = 4) {
  let best = -1;
  let bestZ = Infinity;
  for (let i = 0; i < n; i++) {
    if (!proj.v[i] || (visible && !visible[i])) continue;
    const r = Math.max(radii[i] * proj.s[i], 3) + slack;
    const dx = proj.x[i] - mx;
    const dy = proj.y[i] - my;
    if (dx * dx + dy * dy <= r * r && proj.z[i] < bestZ) {
      best = i;
      bestZ = proj.z[i];
    }
  }
  return best;
}
