'use strict';
// Sensor-local XYZ visualization; this does not accumulate a world map.
window.CloudView = class {
  constructor(canvas) {
    this.canvas = canvas; this.points = []; this.yaw = -0.7; this.pitch = 0.65; this.zoom = 32;
    let drag = null;
    canvas.addEventListener('pointerdown', e => {
      drag = [e.clientX, e.clientY]; canvas.setPointerCapture(e.pointerId);
    });
    canvas.addEventListener('pointermove', e => {
      if (!drag) return;
      this.yaw += (e.clientX - drag[0]) * 0.01;
      this.pitch = Math.max(-1.5, Math.min(1.5, this.pitch + (e.clientY - drag[1]) * 0.01));
      drag = [e.clientX, e.clientY]; this.draw();
    });
    canvas.addEventListener('pointerup', () => { drag = null; });
    canvas.addEventListener('pointercancel', () => { drag = null; });
    canvas.addEventListener('wheel', e => {
      e.preventDefault(); this.zoom = Math.max(2, Math.min(400, this.zoom * Math.exp(-e.deltaY * 0.001))); this.draw();
    }, {passive: false});
    new ResizeObserver(() => this.draw()).observe(canvas);
  }
  set(points) { this.points = points; this.draw(); }
  draw() {
    const c = this.canvas, ctx = c.getContext('2d');
    const width = c.clientWidth, height = c.clientHeight;
    if (!width || !height) return;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    c.width = width * ratio; c.height = height * ratio; ctx.scale(ratio, ratio);
    ctx.fillStyle = '#0a1420'; ctx.fillRect(0, 0, width, height);
    const cy = Math.cos(this.yaw), sy = Math.sin(this.yaw), cp = Math.cos(this.pitch), sp = Math.sin(this.pitch);
    const project = ([x,y,z]) => {
      const horizontal = x * cy - y * sy, depth = x * sy + y * cy;
      return [width * 0.45 + horizontal * this.zoom, height * 0.55 - (z * cp + depth * sp) * this.zoom];
    };
    for (let grid = -10; grid <= 10; grid++) {
      ctx.strokeStyle = grid === 0 ? '#36566e' : '#172e40'; ctx.lineWidth = 1;
      for (const segment of [[[grid,-10,0],[grid,10,0]],[[-10,grid,0],[10,grid,0]]]) {
        const a=project(segment[0]), b=project(segment[1]); ctx.beginPath();ctx.moveTo(...a);ctx.lineTo(...b);ctx.stroke();
      }
    }
    for (const point of this.points) {
      const [x,y] = project(point);
      ctx.fillStyle = `hsl(${Math.max(20, Math.min(220, 180 - point[2] * 35))},85%,65%)`;
      ctx.fillRect(x, y, 2, 2);
    }
    for (const [end, color, label] of [[[2,0,0],'#ff7f7f','X'],[[0,2,0],'#84e39b','Y'],[[0,0,2],'#83baff','Z']]) {
      const a=project([0,0,0]),b=project(end);ctx.strokeStyle=color;ctx.fillStyle=color;
      ctx.beginPath();ctx.moveTo(...a);ctx.lineTo(...b);ctx.stroke();ctx.fillText(label,b[0]+5,b[1]);
    }
  }
};
