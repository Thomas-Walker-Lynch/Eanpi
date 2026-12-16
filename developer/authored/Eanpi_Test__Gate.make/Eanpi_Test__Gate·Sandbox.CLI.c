/*
  Eanpi_Test__Gate·Sandbox - the gate of the Sandbox language, through which
  Eanpi's Mount tests get the few privileged things they need: FUSE mounts in
  the tester's sandbox, temporary accounts, and stand-ins running under them.
  Man-In-Grey's general gate with the language name and the guard's and
  interpreter's paths fixed.

  Installed by consumer/Eanpi_Test/Eanpi_Test_install setuid and setgid root,
  in /usr/local/lib/Eanpi_Test/Eanpi_Test__Gate/, so that the guard and the
  interpreter, Sandbox·Guard.py and Sandbox·Interpreter.py in the directory
  above, run with root's rights, while the gate tells them, from the kernel,
  which account asked.

  Gate.lib.c and libMan_In_Grey.a come from Man-In-Grey's promoted
  consumer/Man_In_Grey__Gate/, through Eanpi_Test__Gate.mk.
*/
#include "Gate.lib.c"

int main(int argc ,char **argv){
  return Man_In_Grey__Gate·Gate·run("Sandbox" ,"../Sandbox·Guard.py" ,"../Sandbox·Interpreter.py" ,argc ,argv);
}
