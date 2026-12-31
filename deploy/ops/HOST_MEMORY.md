# Host memory: container limits and a swap file (E2, decision AD-13)

The droplet has 2 vCPU, ~3.8 GiB RAM, **no swap and no container memory limits** today:
when analysis, slicing and an LLM job peak together, the kernel OOM killer picks a victim
host-wide (possibly Caddy or the API). Nothing here is applied by the release itself.

## Container limits (in deploy/docker-compose.yml; take effect when a service is recreated)

| Service | Limit | Reservation | Basis |
|---|---|---|---|
| worker | 1,792 MiB | 512 MiB | Pre-P3 legacy engine: 1.25 M SLOC peaked at 1,289 MiB anon (Phase 6A). The single engine is measured in validation/P3/capacity; re-derive this limit from it |
| worker_slice | 1 GiB | 192 MiB | Pre-P3 legacy bundle at 1.1 M: ~0.7 GB; see validation/P3/capacity for the engine |
| worker_llm | 1 GiB | 256 MiB | tokenizer at 1.1 M: ~0.6 GB |
| api / frontend | 512 MiB | 256 / 192 MiB | idle ~130 / 55 MiB |
| pviz-mcp-server / worker_llm_export / caddy | 256 / 256 / 128 MiB | - | small |

The limits overcommit on purpose (sum ~5.4 GiB): their job is to make an outlier die inside
its own container. With REL-1 a killed analysis is retried or refunded.

## Swap file (separately approved host change; low-traffic window; reversible)

```bash
# as root on the droplet
fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
sysctl -w vm.swappiness=10 && echo 'vm.swappiness=10' > /etc/sysctl.d/99-pviz-swap.conf
# verify
swapon --show; free -m; cat /proc/sys/vm/swappiness
```

Rollback: `swapoff /swapfile && rm /swapfile`, remove the fstab line and the sysctl file.
Watch `MemAvailable` and swap use in the watchdog for the first week; sustained swapping
means the size cap or the droplet size must change (AD-cap, AD-10).
