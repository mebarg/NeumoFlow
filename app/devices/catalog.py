"""Built-in descriptors, importable without loading USB or Qt."""
from .base import DriverDescriptor

CPFS = DriverDescriptor('cpfs-d', 'CPFS/D USB', frozenset({'fvc', 'svc', 'mvv'}),
                        can_zero=True, calibration_profile='cpfs',
                        timing='sample-index', sample_rate_hz=100,
                        quality_profile='neumoflow-fvc-100hz-v1')

MIR = DriverDescriptor('mir-minispir-ii', 'MIR MiniSpir II',
                       frozenset({'fvc', 'svc', 'mvv'}), timing='host-monotonic-delivery',
                       calibration_profile='mir-verification', can_adjust_calibration=True)

SPIROBANK = DriverDescriptor('mir-spirobank-ii', 'MIR Spirobank II New',
                            frozenset({'fvc', 'svc', 'mvv'}), timing='host-monotonic-delivery',
                            calibration_profile='mir-verification', can_adjust_calibration=True)
