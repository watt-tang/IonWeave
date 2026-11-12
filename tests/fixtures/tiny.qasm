OPENQASM 2.0;
include "qelib1.inc";
qreg a[4];
creg c[4];
h a[1];
cx a[1],a[3];
measure a[3] -> c[3];
