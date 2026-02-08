# Engineering a Resilient Competitive Programming Environment:  
## Deploying DOMjudge on RunPod – A Comprehensive Guide

The successful orchestration of an International Collegiate Programming Contest (ICPC) now increasingly depends on replacing legacy server management with agile, containerized cloud deployments. Ensuring precise resource control, the security of user code, and high availability under load is essential. RunPod, as a cloud platform for high-performance CPU and GPU pods, offers the elasticity and reliability needed for a modern DOMjudge deployment. This document provides a structured, step-by-step strategy for deploying DOMjudge on RunPod, examining architecture, security, and operational workflows.

---

## Architectural Overview

The DOMjudge system consists of three main components:

- **Data Layer:** MariaDB (or MARIADB) database.
- **Application Layer:** The DOMserver (built on Symfony/PHP).
- **Execution Layer:** Judgehosts for sandboxed evaluation.

Each layer has specific resource and OS requirements, summarized below:

| Component   | CPU                | RAM        | Storage     | OS                   |
|:------------|:-------------------|:-----------|:------------|:---------------------|
| DOMserver   | 4+ vCPUs           | 8 GB+      | 20 GB SSD   | Ubuntu/Debian Linux  |
| MariaDB     | 2+ vCPUs           | 16 GB+     | 50 GB (persistent) | Ubuntu/Debian Linux  |
| Judgehost   | 1 physical core/daemon | 2 GB+/daemon | 10 GB (chroot) | Linux (Kernel 5.19+) |

- **Judgehosts** need modern Linux (ideally 5.19+), as they use cgroups v2 for secure code isolation.

---

## Infrastructure Choices on RunPod

- **Pods vs. Bare Metal:**  
  - *Pods* run on virtualized servers (5–10% overhead), but suit most roles (DOMserver, MariaDB).
  - *Bare Metal* delivers full hardware access and is best for latency-sensitive Judgehosts.

### Storage Options

| Storage Type      | Persistence   | Performance      | Shared? | Cost (approx)      |
|-------------------|--------------|------------------|---------|--------------------|
| Container Disk    | Volatile     | Fastest (local)  | No      | $0.10/GB/month     |
| Volume Disk       | Semi-perm.   | Reliable         | No      | $0.10/GB/month     |
| **Network Volume**| Permanent    | Variable         | Yes     | $0.07/GB/month     |

> **Recommendation:** Use *Network Volume* for persistent, shareable contest data (database, chroot).

---

## Phase 1: Environment Preparation & Networking

- **Global Networking:**  
  Enables pods to securely communicate via private DNS (`POD_ID.runpod.internal`), avoiding unstable public IPs.
- **Setup Steps:**
  1. Enable "Global Networking" for all relevant pods.
  2. Bind internal services (MariaDB, etc.) to `0.0.0.0`.
  3. Use SSH key pairs (`ssh-keygen -t ed25519`); register public key on RunPod for secure admin access.
  4. For direct connections (db/API), configure TCP port mapping as needed.

---

## Phase 2: Deploying the Data Layer (MariaDB)

1. **Launch a MariaDB Pod**  
   - Attach a Network Volume at `/var/lib/mariadb`.
   - Set environment:
     - `MARIADB_ROOT_PASSWORD`
     - `MARIADB_DATABASE=domjudge`
     - `MARIADB_USER`
     - `MARIADB_PASSWORD`
2. **Tune MariaDB:**  
   Edit `my.cnf` for high concurrency:
   - `bind-address = 0.0.0.0`
   - `max_connections = 1000`
   - `innodb_buffer_pool_size ≈ 70–80%` of pod RAM

Record the internal DNS host for application connection.

---

## Phase 3: Deploying the DOMserver

- **Docker-based Deployment:**  
  Use a prebuilt image with Nginx, PHP-FPM, DOMjudge.
- **Initial Setup:**
  - Configure MariaDB connection (`bin/dj_setup_database`).
  - Adjust configuration:
    - Increase `client_max_body_size` (e.g., `2G` in Nginx).
    - In `php.ini`/`domjudge-fpm.conf`: set `upload_max_filesize=2G`, `memory_limit=-1`, `post_max_size=2G`, `max_execution_time=300`.
- **API/Judgehost User:**
  - Log into DOMserver (via public proxy URL) using the initial admin password.
  - Create a "judgehost" user and store its credentials in `etc/restapi.secret` for Judgehosts, along with the internal API endpoint URL.

---

## Phase 4: Deploying Judgehosts

- **Privileged Mode:**  
  Judgehosts require privileged containers (for cgroups and Linux namespaces).
    - On POD/VM: Enable "Privileged Mode", ensuring `/sys` is writable.
- **Host Kernel (for self-managed VMs):**  
  If possible, edit `/etc/default/grub`, e.g.:
  ```
  GRUB_CMDLINE_LINUX_DEFAULT="quiet cgroup_enable=memory swapaccount=1 systemd.unified_cgroup_hierarchy=0"
  ```
  Then `update-grub` and reboot.
- **Chroot Environment:**  
  Build once with `bin/dj_make_chroot` on persistent storage. Mount the chroot into all Judgehosts.
- **CPU Pinning:**  
  To reduce “noisy neighbor” effect, start each judgedaemon with `-n` to pin to a CPU core:
  ```bash
  judgedaemon -n 1   # core 1
  judgedaemon -n 2   # core 2
  ```
  (Reserve core 0 for kernel/scheduler tasks.)

---

## Phase 5: Automation with RunPod CLI

- **runpodctl tool:**  
  Deploy/manage pods programmatically. Example:
  ```
  runpodctl create pods --name judge-node-01 --image "domjudge/judgehost:latest" --gpuType "NVIDIA A40" --volumeSize 100 --args "bash -c '/start.sh'"
  ```
  All pods come with `runpodctl` and a pod-specific API key.

- **Peer-to-Peer File Transfer:**
  - Source: `runpodctl send large-dataset.zip` (outputs secure code).
  - Target: `runpodctl receive <code>`  
  This is faster than cloud storage uploads.

---

## Step-by-Step Deployment Summary

1. **Account & Global Setup**
    - Register with RunPod, set SSH keys, create a Network Volume (recommend 100GB+).
2. **MariaDB Layer**
    - Start a pod, attach storage, set environment vars. Note internal DNS name.
3. **DOMserver**
    - Deploy with appropriate vars, expose port 80, initialize DB, create judgehost user.
4. **Judgehost Template**
    - Privileged pod, mount chroot, set up `etc/restapi.secret`:
      ```
      default http://domserver-xyz.runpod.internal/api judgehost [JudgehostPassword]
      ```
    - Save as a custom template for scaling.
5. **Cluster Scaling**
    - Deploy needed Judgehosts using the template. For ~100 teams, 10–15 Judgehost cores are typically adequate.

---

## Technical & Security Considerations

- **CPU Determinism:**  
  Estimate necessary Judgehosts by expected submission load. For example:
  ```
  Submissions/minute = 6,000 submissions / 300 minutes = 20 submissions/min
  ```
  With 5s average exec time, require at least 2 judging-cores for load, scaling 5–10x for peak.
- **Swap Management:**  
  Cgroup-based limits require kernel `swapaccount=1`. Check with `cat /proc/cmdline`. Prefer pods where swap limits are enabled.
- **Sandbox Hardening:**  
  - Drop unnecessary container capabilities.
  - Apply strict AppArmor/Seccomp profiles (if possible).
  - runguard disables networking for running code by default.
- **Scoreboard Protection:**  
  Expose DOMserver via RunPod HTTP proxy (benefits from Cloudflare DDoS/TLS), but be aware of the proxy timeout limit (100s).
- **I/O Optimization:**  
  - Use fast Volume Disks (local) for unzip/tmp, then move to persistent Network Volume.
  - Set `innodb_log_file_size` ≥ 1GB for efficient MariaDB writes.
  - Prefer background/CLI problem imports for very large problem sets.

---

## Final Recommendations

A robust DOMjudge deployment on RunPod depends on:

- Judgehosts running in Privileged Mode for accurate resource accounting.
- CPU pinning for repeatable execution timing.
- Persistent Network Volume for all shared and critical state.
- Global Networking for secure, internal traffic only.

By following these structured best practices and process steps, competition organizers can ensure a highly available, scalable, and fair contest environment suitable for major programming events.

