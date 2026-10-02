'use strict';
// Fixed odometry coordinates. Never accumulate unregistered sensor-local scans.
window.CloudMap = class {
  // 2026-10-02 owner measurements/photo; approximate, not precision calibration.
  // Floor to L2 bottom 0.43 m minus standing body origin about 0.32 m.
  static get defaultMount() { return [.20,0,.11,0,0,0]; }
  constructor() { this.voxels = new Map(); this.session = null; this.sequence = null; }
  clear() { this.voxels.clear(); this.session = null; this.sequence = null; }
  static rotate([x,y,z], [qx,qy,qz,qw]) {
    const tx=2*(qy*z-qz*y), ty=2*(qz*x-qx*z), tz=2*(qx*y-qy*x);
    return [x+qw*tx+qy*tz-qz*ty,y+qw*ty+qz*tx-qx*tz,z+qw*tz+qx*ty-qy*tx];
  }
  static transform(point, pose, mount) {
    let [x,y,z] = point;
    const [r,p,w] = mount.slice(3).map(v => v*Math.PI/180);
    [y,z] = [Math.cos(r)*y-Math.sin(r)*z,Math.sin(r)*y+Math.cos(r)*z];
    [x,z] = [Math.cos(p)*x+Math.sin(p)*z,-Math.sin(p)*x+Math.cos(p)*z];
    [x,y] = [Math.cos(w)*x-Math.sin(w)*y,Math.sin(w)*x+Math.cos(w)*y];
    return this.rotate([x+mount[0],y+mount[1],z+mount[2]],pose.quaternion).map((v,i)=>v+pose.xyz[i]);
  }
  add(cloud, mount, now) {
    if (!mount || cloud.state !== 'fresh' || !cloud.pose || cloud.frame !== 'unilidar_lidar') return false;
    const pose=cloud.pose;
    if (this.session !== pose.session) { this.clear(); this.session=pose.session; }
    if (this.sequence === cloud.sequence) return true;
    this.sequence=cloud.sequence;
    const observed = now - cloud.age_seconds*1000;
    for (const point of cloud.points) {
      const world=window.CloudMap.transform(point,pose,mount);
      const key=world.map(v=>Math.round(v/.05)).join(',');
      this.voxels.delete(key); this.voxels.set(key,{point:world,time:observed});
    }
    while(this.voxels.size>40000) this.voxels.delete(this.voxels.keys().next().value);
    return true;
  }
  points(now, seconds) {
    for(const [key,value] of this.voxels) if(now-value.time>=seconds*1000) this.voxels.delete(key);
    return Array.from(this.voxels.values(),v=>v.point);
  }
};
