// Metrics of an nginx container (epicstaff-nginx, frontend) in the Prometheus text format: the
// container's CPU and memory under the names every EpicStaff service uses (wire contract with
// src/monitoring/prometheus/rules), the start time of nginx, and its connections.
//
// nginx runs a new copy of this module for every request, so nothing is kept between requests:
// every value is read when Prometheus asks.
import fs from 'fs';

const CGROUP_DIRECTORY = '/sys/fs/cgroup/';
// The kernel reports process times in clock ticks: 100 a second on every Linux that Docker runs on.
const CLOCK_TICKS_PER_SECOND = 100;

// The text of a file, or null when it cannot be read.
function readText(path) {
    try {
        return fs.readFileSync(path, 'utf8');
    } catch (error) {
        return null;
    }
}

// The first group of `pattern` in a file as a number, or null: a missing file (cgroup v1) and
// a value that is not a number (a memory limit of "max") leave their metric out.
function numberFrom(path, pattern) {
    const text = readText(path);
    const match = text === null ? null : text.match(pattern);
    return match === null ? null : Number(match[1]);
}

// When nginx (process 1 of the container) started, in seconds since the Unix epoch: the time
// the host booted plus the process's start time after boot.
function startTimeSeconds() {
    const bootTime = numberFrom('/proc/stat', /^btime (\d+)$/m);
    const processStat = readText('/proc/1/stat');
    if (bootTime === null || processStat === null) {
        return null;
    }
    // The fields after the command name, which is in brackets and may hold spaces: the start
    // time is field 22 of the line, the 20th after the name.
    const fields = processStat.slice(processStat.lastIndexOf(')') + 2).split(' ');
    return bootTime + Number(fields[19]) / CLOCK_TICKS_PER_SECOND;
}

// One metric as text, or nothing when it has no value.
function metric(name, type, help, value) {
    if (value === null) {
        return '';
    }
    return `# HELP ${name} ${help}\n# TYPE ${name} ${type}\n${name} ${value}\n`;
}

function metrics(request) {
    const cpuMicroseconds = numberFrom(CGROUP_DIRECTORY + 'cpu.stat', /^usage_usec (\d+)$/m);
    let body = metric(
        'epicstaff_container_cpu_seconds_total',
        'counter',
        'CPU time the container has used, in seconds.',
        cpuMicroseconds === null ? null : cpuMicroseconds / 1000000
    );
    body += metric(
        'epicstaff_container_memory_bytes',
        'gauge',
        'Memory the container uses now, in bytes.',
        numberFrom(CGROUP_DIRECTORY + 'memory.current', /^(\d+)\s*$/)
    );
    body += metric(
        'epicstaff_container_memory_limit_bytes',
        'gauge',
        'Memory limit of the container, in bytes.',
        numberFrom(CGROUP_DIRECTORY + 'memory.max', /^(\d+)\s*$/)
    );
    body += metric(
        'process_start_time_seconds',
        'gauge',
        'Start time of nginx since the Unix epoch, in seconds.',
        startTimeSeconds()
    );
    ['active', 'reading', 'writing', 'waiting'].forEach(function (state) {
        body += metric(
            `nginx_connections_${state}`,
            'gauge',
            `Client connections of nginx: ${state}.`,
            Number(request.variables[`connections_${state}`])
        );
    });
    request.headersOut['Content-Type'] = 'text/plain; version=0.0.4; charset=utf-8';
    request.return(200, body);
}

export default { metrics };
