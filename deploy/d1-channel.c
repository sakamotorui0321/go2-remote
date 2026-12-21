/* Jetson DDS interface. No homing or power-off commands. */
#include <stdint.h>
#include <stdio.h>
#include <math.h>
#include <string.h>
#include <dds/dds.h>
#include "Arm.h"

static dds_entity_t reader, writer;
enum { SERVO_TOPICS = 2 };
static const char *const servo_names[SERVO_TOPICS] = {
    "current_servo_angle", "rt/current_servo_angle"
};
static dds_entity_t servo_readers[SERVO_TOPICS];
static int accepted_servo_topic;
static int64_t last_feedback_time, last_servo_time;
static const int joint_limit[] = {135, 90, 90, 135, 90, 135};

int init_channels(void) {
    memset(servo_readers, 0, sizeof servo_readers);
    accepted_servo_topic = 0;
    last_feedback_time = last_servo_time = 0;
    dds_entity_t p = dds_create_participant(0, NULL, NULL);
    if (p < 0) return -1;
    dds_entity_t feedback = dds_create_topic(p, &unitree_arm_msg_dds__ArmString__desc,
                                             "rt/arm_Feedback", NULL, NULL);
    dds_qos_t *q = dds_create_qos();
    dds_qset_reliability(q, DDS_RELIABILITY_BEST_EFFORT, 0);
    dds_qset_history(q, DDS_HISTORY_KEEP_LAST, 32);
    reader = dds_create_reader(p, feedback, q, NULL);
    dds_delete_qos(q);
    if (reader < 0) return -1;
    dds_entity_t command = dds_create_topic(p, &unitree_arm_msg_dds__ArmString__desc,
                                            "rt/arm_Command", NULL, NULL);
    q = dds_create_qos();
    dds_qset_reliability(q, DDS_RELIABILITY_RELIABLE, DDS_MSECS(80));
    dds_qset_durability(q, DDS_DURABILITY_VOLATILE);
    dds_qset_lifespan(q, DDS_MSECS(250));
    writer = dds_create_writer(p, command, q, NULL);
    dds_delete_qos(q);

    /* Both optional readers are passive. Failure to set up either of
     * them must not disable the original feedback/command path. */
    for (int i = 0; i < SERVO_TOPICS; i++) {
        dds_entity_t topic = dds_create_topic(p, &unitree_arm_msg_dds__PubServoInfo__desc,
                                              servo_names[i], NULL, NULL);
        if (topic <= 0) continue;
        q = dds_create_qos();
        if (!q) continue;
        dds_qset_reliability(q, DDS_RELIABILITY_BEST_EFFORT, 0);
        dds_qset_history(q, DDS_HISTORY_KEEP_LAST, 1);
        servo_readers[i] = dds_create_reader(p, topic, q, NULL);
        dds_delete_qos(q);
    }
    return 0;
}

int matched(void) {
    return writer > 0 && dds_get_matched_subscriptions(writer, NULL, 0) == 1;
}

/* Identify the service instance, not just the topic name. */
static char source[33], receiver[33];
static void identify(char *dest, dds_builtintopic_endpoint_t *endpoint) {
    dest[0] = 0;
    if (endpoint) {
        for (int i=0; i<16; i++)
            snprintf(dest+2*i, 3, "%02x", endpoint->participant_key.v[i]);
        dds_builtintopic_free_endpoint(endpoint);
    }
}

const char *sample_source(void) { return source; }
const char *command_peer(void) {
    dds_instance_handle_t handle;
    if (writer <= 0 || dds_get_matched_subscriptions(writer, &handle, 1) != 1) return "";
    identify(receiver, dds_get_matched_subscription_data(writer, handle));
    return receiver;
}

int sample(char *buf, size_t size) {
    void *data[1] = {NULL};
    dds_sample_info_t info;
    int n = dds_take(reader, data, &info, 1, 1);
    if (n <= 0) return n;
    int length = 0;
    if (info.valid_data) {
        identify(source, dds_get_matched_publication_data(reader, info.publication_handle));
        const char *s = ((unitree_arm_msg_dds__ArmString_*)data[0])->data_;
        if (s) length = snprintf(buf, size, "%s", s);
    }
    dds_return_loan(reader, data, n);
    if (length <= 0 || (size_t)length >= size) return 0;
    last_feedback_time = info.source_timestamp;
    return length;
}

/* DDS source timestamps in ns. Read only after a successful take. */
int64_t feedback_time(void) { return last_feedback_time; }
int64_t servo_time(void) { return last_servo_time; }

/* 1 = SDK topic, 2 = rt/ prefix, 0 = no accepted sample on this call. */
int servo_topic(void) { return accepted_servo_topic; }

/* A missing reader cannot establish uniqueness across both names.
 * Even two writers from a single participant are ambiguous. */
static int unique_servo_writer(dds_instance_handle_t *handle) {
    int selected = 0;
    for (int i = 0; i < SERVO_TOPICS; i++) {
        if (servo_readers[i] <= 0) return 0;
        dds_instance_handle_t candidate;
        int n = dds_get_matched_publications(servo_readers[i], &candidate, 1);
        if (n == 0) continue;
        if (n != 1 || selected) return 0;
        selected = i + 1;
        *handle = candidate;
    }
    return selected;
}

int servo6(double *value, const char *expected_guid) {
    accepted_servo_topic = 0;
    if (!value || !expected_guid || !*expected_guid) return -1;
    dds_instance_handle_t handle = 0, current = 0;
    int topic = unique_servo_writer(&handle);
    if (!topic) return -1;
    dds_entity_t servo_reader = servo_readers[topic - 1];
    char guid[33];
    identify(guid, dds_get_matched_publication_data(servo_reader, handle));
    if (strcmp(guid, expected_guid)) return -1;

    void *data[1] = {NULL};
    dds_sample_info_t info;
    int n = dds_take(servo_reader, data, &info, 1, 1);
    if (n <= 0) return n == 0 ? 0 : -1;
    double raw = NAN;
    if (info.valid_data && info.publication_handle == handle && data[0])
        raw = ((unitree_arm_msg_dds__PubServoInfo_*)data[0])->servo6_data_;
    /* Reject queued samples from a former writer and changes during take. */
    if (dds_return_loan(servo_reader, data, n) != 0 || !isfinite(raw)
            || info.source_timestamp <= 0 || info.source_timestamp == INT64_MAX
            || unique_servo_writer(&current) != topic
            || current != handle) return -1;
    *value = raw;
    accepted_servo_topic = topic;
    last_servo_time = info.source_timestamp;
    return 1;
}

int power_on(int seq, const char *peer) {
    if (seq < 100 || seq >= 32100 || !matched() || !peer || !*peer
            || strcmp(peer, command_peer())) return -1;
    char json[120];
    snprintf(json, sizeof json,
             "{\"seq\":%d,\"address\":1,\"funcode\":6,\"data\":{\"power\":1}}", seq);
    unitree_arm_msg_dds__ArmString_ msg = {.data_ = json};
    return dds_write(writer, &msg);
}

int step_joint(int seq, int joint, double target, const char *peer, int delay_ms) {
    if (joint < 0 || joint >= 6 || !isfinite(target) || fabs(target) > joint_limit[joint]
            || delay_ms < 0 || delay_ms > 650
            || seq < 100 || seq >= 32100 || !matched() || !peer || !*peer
            || strcmp(peer, command_peer())) return -1;
    char json[180];
    snprintf(json, sizeof json,
             "{\"seq\":%d,\"address\":1,\"funcode\":1,\"data\":{\"id\":%d,\"angle\":%.1f,\"delay_ms\":%d}}",
             seq, joint, target, delay_ms);
    unitree_arm_msg_dds__ArmString_ msg = {.data_ = json};
    return dds_write(writer, &msg);
}

/* One synchronized sample. The seventh slot holds the independently
 * verified servo angle, never a gripper opening in millimetres. */
int step_sync(int seq, const double *q, double verified_j6, const char *peer) {
    if (!q || seq < 100 || seq >= 32100 || !peer || !*peer
            || !isfinite(verified_j6) || verified_j6 < -20.0 || verified_j6 > 50.0
            || q[6] != verified_j6) return -1;
    for (int i = 0; i < 6; i++)
        if (!isfinite(q[i]) || fabs(q[i]) > joint_limit[i]) return -1;
    char json[256];
    int n = snprintf(json, sizeof json,
             "{\"seq\":%d,\"address\":1,\"funcode\":2,\"data\":{\"mode\":0,"
             "\"angle0\":%.1f,\"angle1\":%.1f,\"angle2\":%.1f,\"angle3\":%.1f,"
             "\"angle4\":%.1f,\"angle5\":%.1f,\"angle6\":%.1f}}",
             seq, q[0], q[1], q[2], q[3], q[4], q[5], verified_j6);
    if (n < 0 || (size_t)n >= sizeof json || !matched()
            || strcmp(peer, command_peer())) return -1;
    unitree_arm_msg_dds__ArmString_ msg = {.data_ = json};
    return dds_write(writer, &msg);
}
