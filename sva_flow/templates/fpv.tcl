# EvoSVA JasperGold FPV template.
# Placeholders are rendered by sva_flow/scripts/run_nice.py before upload.

clear -all

set FPV_ROOT    {{REMOTE_WORKDIR}}
set DES_PATH    $FPV_ROOT/rtl
set SVA_PATH    $FPV_ROOT/sva
set BIND_PATH   $FPV_ROOT/bind
set FLIST_ROOT  $FPV_ROOT/filelist
set RPT_ROOT    $FPV_ROOT/reports

if {![file exists $RPT_ROOT]} {
  file mkdir $RPT_ROOT
}

# Coverage model setup must happen before elaborate.
# all = formal + stimuli/checker coverage families; model coverage is useful for RTL coverage views.
check_cov -init -type all -model {branch toggle statement} -toggle_ports_only

analyze -sv -f $FLIST_ROOT/design.f

elaborate -top {{TOP}}

clock {{CLOCK}}
{{RESET_COMMAND}}

prove -all -time_limit {{PROVE_TIME_LIMIT}}s

# Measure the coverage families used by the reports below.
check_cov -measure -type {coi stimuli proof bound} -time_limit {{COVERAGE_TIME_LIMIT}}s

# Formal coverage summary.
check_cov -report -type formal \
  -report_file $RPT_ROOT/{{DESIGN}}.{{VERSION}}.formal_coverage.rpt -force

# RTL model coverage summaries.
check_cov -report -model branch \
  -report_file $RPT_ROOT/{{DESIGN}}.{{VERSION}}.branch_coverage.rpt -force

check_cov -report -model toggle \
  -report_file $RPT_ROOT/{{DESIGN}}.{{VERSION}}.toggle_coverage.rpt -force

check_cov -report -model statement \
  -report_file $RPT_ROOT/{{DESIGN}}.{{VERSION}}.statement_coverage.rpt -force

# COI checker details.
check_cov -report -type checker -checker_mode coi \
  -report_file $RPT_ROOT/{{DESIGN}}.{{VERSION}}.checker_coi.rpt -force

# Proof-core checker details.
check_cov -report -type checker \
  -report_file $RPT_ROOT/{{DESIGN}}.{{VERSION}}.checker_proof.rpt -force

# Property result summary.
report -summary -force -result -file $RPT_ROOT/{{DESIGN}}.{{VERSION}}.fpv.rpt

exit
