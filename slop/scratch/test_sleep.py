import tempfile, subprocess, os
code = """#include <Arduino.h>
#include "esp_sleep.h"
#include "driver/rtc_io.h"
void setup() {
    uint64_t mask = (1ULL << 1) | (1ULL << 2) | (1ULL << 3) | (1ULL << 4) | (1ULL << 5);
    esp_sleep_enable_ext1_wakeup(mask, ESP_EXT1_WAKEUP_ANY_LOW);
}
void loop() {}
"""
base = tempfile.mkdtemp()
sketch_dir = os.path.join(base, "mysketch")
os.makedirs(sketch_dir, exist_ok=True)
sketch = os.path.join(sketch_dir, "mysketch.ino")
with open(sketch, "w") as f:
    f.write(code)
cmd = [r"C:\Program Files\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe", "compile", "--fqbn", "esp32:esp32:esp32s3", sketch_dir]
res = subprocess.run(cmd, capture_output=True, text=True)
print("OUT:", res.stdout[:200])
print("ERR:", res.stderr)
print("RET:", res.returncode)
