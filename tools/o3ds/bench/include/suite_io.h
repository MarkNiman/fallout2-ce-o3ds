#pragma once
#include <stddef.h>
#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include "suite.h"

// Only the control thread calls these functions.
bool net_read(int fd, void *data, size_t size, unsigned timeout_s);
bool net_write(int fd, void *data, size_t size);
int net_open_udp(const struct sockaddr_in *local, const struct sockaddr_in *peer);
bool net_reference(int fd, int udp, uint32_t cookie, unsigned index);
const char *suite_session(int tcp, const struct sockaddr_in *local, const struct sockaddr_in *peer);
