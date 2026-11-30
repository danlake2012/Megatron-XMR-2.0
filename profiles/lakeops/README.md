# Lakeops Fedora/Linux checklist

## Worker profiles

These JSON files are opt-in templates for XMRig on Monero RandomX. The Start Pool service builds its own configuration and keeps the miner under a thermal guard. Opening the optimizer only reads telemetry. To trial a template under the guard, use its CPU and RandomX sections in that worker's managed profile and restart only that worker. Keep the existing endpoint, tunnel and guard. Running a second XMRig beside the service would invalidate the measurement.

- **megatron.json** starts the Ryzen 7 **7700X** on 11 logical CPUs, including all eight physical cores on the measured topology. The three reserved 1 GiB pages previously gave full dataset coverage. Record the single-DIMM baseline before a memory upgrade. With a matched dual-channel pair, repeat 11, 12, 14 and 16 threads at stock memory settings before enabling EXPO. For planning, 0–15% improvement on the roughly 8 kH/s baseline would mean 8.0–9.2 kH/s at 11 threads. This is a sensitivity range; the actual dual-channel gain has not been measured.
- **optimus.json** starts the Ryzen 5 **3600** (Zen 2) on all 12 logical CPUs with 2 MiB pages. Its observed baseline was about 6.6 kH/s. The Ryzen settings can also be trialed on a Ryzen 5000 machine after checking its own topology and cache.
- **dell5400.json** starts at three threads; **dell5420.json** starts at eight. Both use automatic assembly selection for Intel. Their observed rates were approximately 1.3 and 1.8 kH/s. Remote profiles require their existing loopback SSH tunnel on port 34333. MEGATRON connects on port 3333.
- Priority 5 is the requested high-priority trial. Keep yield enabled. Fall back to default priority if the desktop, node or guard becomes sluggish. Check affinity IDs on each host with `lscpu -e=CPU,CORE,SOCKET,NODE`. Prefer physical cores first when running a partial thread set.
- The Ryzen templates request the built-in MSR preset and restoration on exit. Check the startup log for successful application; a JSON flag alone cannot grant the worker MSR access. The Dell templates leave MSR disabled. Keep the pool, wallet and dashboard unprivileged.

## Verify on Linux

1. Check the running worker log on MEGATRON (substitute its service instance for other workers). Look for the actual dataset allocation, ready thread count, MSR result and accepted work.

       journalctl --user -b -u lakeops-worker@megatron.service --no-pager | grep -Ei 'allocated|ready threads|msr|accepted' | tail -40

2. Check reservations and free pages on each host. In-use pages reduce the free count. MEGATRON already reserves three 1 GiB pages and 1,280 2 MiB pages at boot.

       grep -H . /sys/kernel/mm/hugepages/*/{nr_hugepages,free_hugepages}
       tr ' ' '\n' </proc/cmdline | grep -E '^hugepages(z)?='

3. Check driver, governor and energy preference. Keep these fixed during A/B comparisons.

       cat /sys/devices/system/cpu/cpufreq/policy0/{scaling_driver,scaling_governor}
       cat /sys/devices/system/cpu/cpufreq/policy0/energy_performance_preference
       ls -l /dev/cpu/0/msr

4. Compare steady-state hashrate, intake temperature, CPU temperature and wall watts. Enter measured watts in the report. Zero leaves efficiency unknown. Use incremental watts above idle if the machine stays on anyway; use full mining watts for a dedicated miner. Set “Usual °C” from a stable run. The report flags a rise of 5°C above that worker's baseline and compares the rise with its peers.

5. For cooler Ryzen operation, trial the firmware's supported Eco or package-power preset first. Keep the prior BIOS profile and change one setting at a time. If trying Curve Optimizer, begin with the smallest negative increment available. Test loaded and idle operation, accepted work and hardware errors before declaring a 24/7 profile stable. Revert on errors or unexplained restarts. Check Linux hardware-error messages with:

       journalctl -k -b --grep='Hardware Error|Machine Check|EDAC.*error'
