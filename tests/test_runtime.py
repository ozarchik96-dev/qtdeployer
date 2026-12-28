import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "deploy_runtime.cmake"


@unittest.skipUnless(
    sys.platform == "linux" and all(shutil.which(tool) for tool in ("cmake", "gcc", "objdump", "patchelf")),
    "requires Linux with CMake, GCC, binutils and patchelf",
)
class RuntimeTest(unittest.TestCase):
    def test_plugin_dependencies_relocate_and_cannot_fall_back_to_host(self):
        with tempfile.TemporaryDirectory(prefix="runtime test ") as tmp:
            root = Path(tmp)
            kit = root / "selected kit"
            sdk = root / "external libraries"
            package = root / "staged app"
            module = Path("plugins/example/nested/module.so")
            kit.mkdir()
            sdk.mkdir()
            (package / module.parent).mkdir(parents=True)

            def compile_c(target, source, *flags):
                subprocess.run(["gcc", "-x", "c", "-", "-o", target, *flags],
                               input=source, text=True, check=True)

            # Use a SONAME also available in the system cache. Only the chosen
            # kit exports our symbol, and the absolute SDK link must not escape.
            compile_c(kit / "leaf.so", "int leaf(void) { return 42; }",
                      "-shared", "-fPIC", "-Wl,-soname,libz.so.1")
            (kit / "libz.so.1").symlink_to(kit / "leaf.so")
            compile_c(sdk / "libbridge.so", "extern int leaf(void); int bridge(void) { return leaf(); }",
                      "-shared", "-fPIC", f"-L{kit}", "-l:libz.so.1")
            (sdk / "libbridge.so").chmod(0o444)
            compile_c(package / module, "extern int bridge(void); int value(void) { return bridge(); }",
                      "-shared", "-fPIC", f"-L{sdk}", "-lbridge", "-Wl,--no-as-needed", "-lgcc_s")
            compile_c(package / "VerySlot2", """
                #include <dlfcn.h>
                int main(int argc, char **argv) {
                    void *plugin = dlopen(argv[1], RTLD_NOW);
                    if (!plugin) return 1;
                    int (*value)(void) = dlsym(plugin, "value");
                    return !value || value() != 42;
                }
            """, "-ldl")

            def deploy(*flags):
                return subprocess.run(
                    ["cmake", f"-DRUNTIME_DIR={package}", f"-DQT_LIB_DIR={kit}",
                     f"-DSEARCH_DIRS={sdk};{kit}", *flags, "-P", SCRIPT],
                    cwd=root, capture_output=True, text=True,
                )

            result = deploy()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((package / "libgcc_s.so.1").is_file())
            self.assertFalse((package / "libc.so.6").exists())
            package = package.rename(root / "moved app")
            result = deploy("-DVERIFY_ONLY=ON")
            self.assertEqual(result.returncode, 0, result.stderr)

            # The SDK is still accessible: verification must ignore it and
            # reject a dependency missing even when installed system-wide.
            for name in ("libbridge.so", "libz.so.1"):
                with self.subTest(missing=name):
                    saved = (package / name).rename(root / name)
                    result = deploy("-DVERIFY_ONLY=ON")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(name, result.stderr)
                    saved.rename(package / name)

            shutil.rmtree(kit)
            shutil.rmtree(sdk)
            subprocess.run([package / "VerySlot2", package / module], cwd=root,
                           env={**os.environ, "LD_LIBRARY_PATH": ""}, check=True)
