#pragma once
#include <systemd/sd-bus.h>
#include <systemd/sd-event.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <limits.h>
#include <unistd.h>

extern sd_event *loop;
extern sd_bus *bus;
extern char runtime[PATH_MAX], config[PATH_MAX], state[PATH_MAX];
extern const char *light_source;
extern bool debug_light;
#define PROXY "net.hadess.SensorProxy"
#define SENSOR_PATH "/net/hadess/SensorProxy"
const char *env_or(const char *key, const char *fallback);
double now(void);
void timer(sd_event_source **slot, double when, sd_event_time_handler_t callback);
void join(char *out, size_t size, const char *dir, const char *name);
double number(const char *dir, const char *name, double fallback);
void atomic_text(const char *path, const char *text);
bool claim(const char *method);
bool get_bool(const char *name);
char *get_string(const char *name);
void keyboard_attach(int fd);
void keyboard_person(const char *line);
void keyboard_detach(void);
void rotation_init(void);
void rotation_observe(const char *value);
void rotation_update(void);
void rotation_lost(void);
void light_init(void);
void light_config(void);
void light_update(void);
void light_changed(void);
void light_proxy(bool available);
void light_cleanup(void);
void light_owner_lost(void);
bool light_listening(void);
bool light_available(void);
void light_select_source(void);
void light_rediscover(void);
extern bool light_only, dry_light, probe_light;
extern const char *mock_file;
int replay_keyboard(void);
int replay_rotation(void);
int replay_light(void);
