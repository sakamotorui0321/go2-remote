#!/usr/bin/env bash
# Only a DDS reader. Build against the robot’s installed Cyclone DDS.
set -e
source ~/go2_env.sh
dir=$(mktemp -d /tmp/go2-d1-read.XXXXXXXX)
cd "$dir"
trap 'rm -f Arm.idl Arm.c Arm.h read.c read_arm; rmdir "$dir"' EXIT
printf '%s\n' 'module unitree_arm { module msg { module dds_ { @final struct ArmString_ { string data_; }; }; }; };' > Arm.idl
idlc Arm.idl
cat > read.c <<'EOF'
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <dds/dds.h>
#include "Arm.h"
int main(void){
 dds_entity_t p=dds_create_participant(0,NULL,NULL);
 dds_entity_t t=dds_create_topic(p,&unitree_arm_msg_dds__ArmString__desc,"rt/arm_Feedback",NULL,NULL);
 dds_qos_t *q=dds_create_qos();
 dds_qset_reliability(q,DDS_RELIABILITY_BEST_EFFORT,0);
 dds_qset_history(q,DDS_HISTORY_KEEP_LAST,32);
 dds_entity_t r=dds_create_reader(p,t,q,NULL);
 if(r<0) return 1;
 int timed=getenv("D1_TIMED")!=NULL;
 setvbuf(stdout,NULL,_IOLBF,0);
 for(;;){
  void *data[32]={0}; dds_sample_info_t si[32];
  int n=dds_take(r,data,si,32,32);
  if(n<0) return 2;
  for(int j=0;j<n;j++) if(si[j].valid_data) {
   const char *message=((unitree_arm_msg_dds__ArmString_*)data[j])->data_;
   if(!message) continue;
   if(timed) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC,&ts);
    dds_builtintopic_endpoint_t *ep=dds_get_matched_publication_data(r,si[j].publication_handle);
    if(!ep) continue;
    for(int k=0;k<16;k++) printf("%02x",ep->participant_key.v[k]);
    dds_builtintopic_free_endpoint(ep);
    printf(" %lld %lld ",(long long)si[j].source_timestamp,(long long)ts.tv_sec*1000000000+ts.tv_nsec);
   }
   puts(message);

  }
  if(n) dds_return_loan(r,data,n);
  dds_sleepfor(DDS_MSECS(timed ? 3 : 50));
 }
}
EOF
prefix=$HOME/cyclonedds_ws/install/cyclonedds
gcc -I"$prefix/include" -L"$prefix/lib" read.c Arm.c -lddsc -o read_arm
timeout "${D1_READ_SECONDS:-3600}" ./read_arm || { rc=$?; [ "$rc" = 124 ] || exit "$rc"; }
