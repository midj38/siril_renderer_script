# Run python siril_render.py --help from this folder for usage.
# Copyright (C) 2026 midj38 <121669264+midj38@users.noreply.github.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
"""Launch the standalone Siril rendering workflow."""

from siril_workflow.siril_render import main


if __name__ == '__main__':
    raise SystemExit(main())