# Mu2e DAQ Dotfiles and other Configuration Files

For the Mu2e DAQ environment we want to centralize the management of dotfiles and other configuration files related to the computing environment.  We want to make sure that all machines get an identical environment on all of their group accounts.

# DAQ Cluster

This is going to apply to the DAQ cluster ONLY (not to my personal laptop)

Testing should be made against the DAQ cluster machines.

# Group Accounts

The mu2edaq group accounts are:
- mu2edaq
- mu2eshift
- mu2edcs
- mu2ecrv
- mu2edb
- mu2eextmon
- mu2epro
- mu2eraw
- mu2estm
- mu2etrig
- mu2etrk
- mu2ecalo
- mu2ecr01
- mu2ecr02
- mu2ecr03
- mu2ecr04
- mu2ecr05
- mu2ecr06

# Login Files

There should be login files for bash, sh, csh install in each account.  Bash should be considered the most common and default shell.

The login files should be modular so that changes can be easily tracked and propagated.  

Use the current login files for mu2eshift on mu2e-mgr-01.fnal.gov as the basis for login setup.

# Executable Paths

In addition to the normal executable paths, there should be user local paths included:

Make sure that:
- ~/bin
- ~/.local/bin

Are included.  

# Man paths

Make sure that the man path is set and that there are user local man paths set

# SSH 

The ssh configuration files should be installed.  These should be the full featured, modular files that include the right jumphosts for the mu2edaq environment.   Make sure that the ssh-selector from the cluster tools repo is installed and configured correctly.

# Deployment

The deployment scripts should be able to run on a single host and account or across multiple accounts and multiple hosts.

# Diagnostics

Provide diagnostics for the installation of the dotfiles.  The diagnostics should include checking the version of the dotfiles that are in place and compare to the repository.  There should be a global diagnostic that can be run that will execute on each host and account and then give a report.

# Tracking Changes

We are going to track changes to the dotfiles so that we know if there are changes that have been made locally or if there are updates that have been made to the repository and need to be pulled back down.

For each file that installed by the package I want there to be a hash manifest that can be checked at login.  If there are differences between the hash manifest and the files on disk then I want a warning message to be be issued.  

I also want the login files to check for updates to their repository and to have the option to pull and install the latest changes.

# Git Setup

There should be a part of the login files that setups up options for git (like the pager to use for git)

# Kerberos

There is special handling for the kerberos cache.  Retain this.

# User functions

Some users want to have additional functions available to them.  These should be broken out into a separate file and then sourced at runtime (or built in by the configuration and install scripts)

# Vault

There is an openbao vault that is running on mu2e-mgr-01.fnal.gov on port 8200.  There should be configuration for this.

# Credentials and other Secrets

Credentials and other Secrets should be loaded from the vault.  Put placeholders for this until everything is up and running properly.

# Switching Git users and other identities

There should be helper functions or scripts that allow for switching the identity of the person who is logged in to the group account (i.e. if I login to the mu2eshift account I may want to switch my github identity at some point, there should be a shell function for this or a script)

The same is true for kerberos tickets and idenitities.  The mu2edaq-kerberos package should have some of this tooling already.  

# Installing supporting packages

Make sure that supporting tools like the github commandline tools are available.  If they aren't then the boostrap process should make sure they are installed.  The same is true for other major toolsets.

