// SPDX-License-Identifier: MIT
pragma solidity ^0.8.34;

/**
 * @title MultiOracleHub
 * @notice Multi-node consensus oracle hub for climate stress test results.
 * Implements M-of-N threshold agreement, data consistency validation,
 * and staleness / heartbeat expiration checks.
 */
contract MultiOracleHub {
    // Custom Errors
    error UnauthorizedOracle(address caller);
    error AlreadySubmitted(uint256 roundId, address oracle);
    error RoundAlreadyFinalized(uint256 roundId);
    error ConsensusFailed(uint256 roundId, string reason);
    error OracleStale(uint256 lastUpdated, uint256 currentTime, uint256 maxStaleness);
    error NoFinalizedRound();
    error InvalidParameters();
    error InsufficientStake(address oracle, uint256 currentStake, uint256 requiredStake);

    // Structs
    struct NodeReport {
        address oracle;
        uint256 portfolioNavUsd; // in cents or whole USD
        uint256 cfLossBps;       // Basis points (10000 = 100.00%)
        uint8 riskTier;          // 1: Normal, 2: Moderate, 3: High
        uint256 payoutRatioBps;  // Basis points (10000 = 100.00%)
        uint256 reportedAt;
    }

    struct ConsensusData {
        uint256 roundId;
        uint256 portfolioNavUsd;
        uint256 cfLossBps;
        uint8 riskTier;
        uint256 payoutRatioBps;
        uint256 finalizedAt;
        bool isFinalized;
        bool hasFailed;
    }

    // State Variables
    address public immutable admin;
    uint256 public consensusThreshold;  // e.g. 2
    uint256 public totalOracles;        // e.g. 3
    uint256 public maxStaleness;        // In seconds (e.g. 86400 = 1 day)
    uint256 public maxToleranceBps;     // Allowed deviation between nodes (e.g. 500 = 5%)
    uint256 public minStake;            // Minimum ETH collateral required when staking enabled
    uint256 public slashedTreasury;     // Accumulated slashed penalties

    mapping(address => bool) public isAuthorizedOracle;
    mapping(address => uint256) public oracleStake;
    mapping(address => uint256) public oracleReputation; // Base = 100, Max = 200, Min = 10
    address[] public oracleList;

    // roundId => reports array
    mapping(uint256 => NodeReport[]) internal _roundReports;
    // roundId => oracle address => hasSubmitted
    mapping(uint256 => mapping(address => bool)) public hasSubmitted;
    // roundId => ConsensusData
    mapping(uint256 => ConsensusData) public consensusRounds;

    uint256 public latestFinalizedRound;

    // Events
    event ReportSubmitted(uint256 indexed roundId, address indexed oracle, uint256 payoutRatioBps, uint8 riskTier);
    event ConsensusReached(uint256 indexed roundId, uint256 portfolioNavUsd, uint8 riskTier, uint256 payoutRatioBps);
    event ConsensusDisputed(uint256 indexed roundId, string reason);
    event OracleRegistered(address indexed oracle);
    event OracleStaked(address indexed oracle, uint256 amount, uint256 totalStake);
    event OracleSlashed(address indexed oracle, uint256 slashedAmount, uint256 newReputation, string reason);
    event StalenessWindowUpdated(uint256 newMaxStaleness);

    modifier onlyAdmin() {
        require(msg.sender == admin, "MultiOracleHub: only admin");
        _;
    }

    modifier onlyOracle() {
        if (!isAuthorizedOracle[msg.sender]) {
            revert UnauthorizedOracle(msg.sender);
        }
        _;
    }

    constructor(
        address[] memory _oracles,
        uint256 _consensusThreshold,
        uint256 _maxStaleness,
        uint256 _maxToleranceBps
    ) {
        require(_oracles.length >= _consensusThreshold && _consensusThreshold > 0, "Invalid threshold");
        admin = msg.sender;
        consensusThreshold = _consensusThreshold;
        totalOracles = _oracles.length;
        maxStaleness = _maxStaleness;
        maxToleranceBps = _maxToleranceBps;

        for (uint256 i = 0; i < _oracles.length; i++) {
            address o = _oracles[i];
            require(o != address(0), "Zero address");
            require(!isAuthorizedOracle[o], "Duplicate oracle");
            isAuthorizedOracle[o] = true;
            oracleReputation[o] = 100; // Initial base reputation weight
            oracleList.push(o);
            emit OracleRegistered(o);
        }
    }

    /**
     * @notice Enables/updates minimum ETH stake requirement for oracle participation.
     */
    function setMinStake(uint256 _minStake) external onlyAdmin {
        minStake = _minStake;
    }

    /**
     * @notice Oracle node stakes ETH collateral to participate in consensus.
     */
    function stakeOracle() external payable onlyOracle {
        require(msg.value > 0, "Zero stake");
        oracleStake[msg.sender] += msg.value;
        emit OracleStaked(msg.sender, msg.value, oracleStake[msg.sender]);
    }

    /**
     * @notice Slashes a misbehaving oracle's stake (25%) and reduces its reputation weight.
     */
    function _slashNode(address oracle, string memory reason) internal {
        uint256 currentStake = oracleStake[oracle];
        uint256 penalty = (currentStake * 2500) / 10000; // 25% stake slash
        if (penalty > 0) {
            oracleStake[oracle] = currentStake - penalty;
            slashedTreasury += penalty;
        }
        uint256 curRep = oracleReputation[oracle];
        uint256 newRep = curRep > 50 ? curRep - 40 : 10; // Floor reputation at 10
        oracleReputation[oracle] = newRep;
        emit OracleSlashed(oracle, penalty, newRep, reason);
    }

    /**
     * @notice Submits a stress-test report from an authorized oracle node.
     */
    function submitReport(
        uint256 roundId,
        uint256 portfolioNavUsd,
        uint256 cfLossBps,
        uint8 riskTier,
        uint256 payoutRatioBps
    ) external onlyOracle {
        if (oracleStake[msg.sender] < minStake) {
            revert InsufficientStake(msg.sender, oracleStake[msg.sender], minStake);
        }
        if (consensusRounds[roundId].isFinalized) {
            revert RoundAlreadyFinalized(roundId);
        }
        if (hasSubmitted[roundId][msg.sender]) {
            revert AlreadySubmitted(roundId, msg.sender);
        }

        hasSubmitted[roundId][msg.sender] = true;
        _roundReports[roundId].push(NodeReport({
            oracle: msg.sender,
            portfolioNavUsd: portfolioNavUsd,
            cfLossBps: cfLossBps,
            riskTier: riskTier,
            payoutRatioBps: payoutRatioBps,
            reportedAt: block.timestamp
        }));

        emit ReportSubmitted(roundId, msg.sender, payoutRatioBps, riskTier);

        // Check if consensus threshold is reached
        if (_roundReports[roundId].length >= consensusThreshold) {
            _tryFinalizeConsensus(roundId);
        }
    }

    /**
     * @dev Internal consensus evaluation logic.
     * Validates agreement on riskTier and checks numerical tolerance on payoutRatioBps.
     */
    function _tryFinalizeConsensus(uint256 roundId) internal {
        NodeReport[] memory reports = _roundReports[roundId];

        // Check 1: Pairwise consistency check on payoutRatioBps and riskTier
        // Uses reputation-weighted aggregation when consensus is reached.
        bool agreement = true;
        uint256 weightedPayout = 0;
        uint256 weightedNav = 0;
        uint256 weightedLoss = 0;
        uint256 totalWeight = 0;
        uint8 baseTier = reports[0].riskTier;

        for (uint256 i = 0; i < consensusThreshold; i++) {
            if (reports[i].riskTier != baseTier) {
                agreement = false;
                break;
            }
            uint256 w = oracleReputation[reports[i].oracle];
            if (w == 0) w = 10;
            weightedPayout += reports[i].payoutRatioBps * w;
            weightedNav += reports[i].portfolioNavUsd * w;
            weightedLoss += reports[i].cfLossBps * w;
            totalWeight += w;

            // Check tolerance against first report
            uint256 diff = reports[i].payoutRatioBps > reports[0].payoutRatioBps
                ? reports[i].payoutRatioBps - reports[0].payoutRatioBps
                : reports[0].payoutRatioBps - reports[i].payoutRatioBps;

            if (diff > maxToleranceBps) {
                agreement = false;
                break;
            }
        }

        if (!agreement) {
            consensusRounds[roundId].hasFailed = true;
            // Slash the diverging/conflicting submitter if stake is posted
            _slashNode(reports[consensusThreshold - 1].oracle, "Diverging Byzantine report");
            emit ConsensusDisputed(roundId, "Inconsistent reports: divergence exceeds tolerance or tier mismatch");
            return;
        }

        // Consensus reached: compute reputation-weighted metrics & reward honest nodes
        uint256 avgPayout = weightedPayout / totalWeight;
        uint256 avgNav = weightedNav / totalWeight;
        uint256 avgLoss = weightedLoss / totalWeight;

        for (uint256 i = 0; i < consensusThreshold; i++) {
            address node = reports[i].oracle;
            if (oracleReputation[node] < 200) {
                oracleReputation[node] = oracleReputation[node] + 10 > 200 ? 200 : oracleReputation[node] + 10;
            }
        }

        consensusRounds[roundId] = ConsensusData({
            roundId: roundId,
            portfolioNavUsd: avgNav,
            cfLossBps: avgLoss,
            riskTier: baseTier,
            payoutRatioBps: avgPayout,
            finalizedAt: block.timestamp,
            isFinalized: true,
            hasFailed: false
        });

        latestFinalizedRound = roundId;
        emit ConsensusReached(roundId, avgNav, baseTier, avgPayout);
    }

    /**
     * @notice Consumes latest verified consensus data.
     * Reverts if data is stale or if no valid consensus round exists.
     */
    function getLatestConsensus()
        external
        view
        returns (
            uint256 roundId,
            uint256 portfolioNavUsd,
            uint256 cfLossBps,
            uint8 riskTier,
            uint256 payoutRatioBps,
            uint256 updatedAt
        )
    {
        if (latestFinalizedRound == 0) {
            revert NoFinalizedRound();
        }

        ConsensusData memory data = consensusRounds[latestFinalizedRound];
        if (!data.isFinalized || data.hasFailed) {
            revert ConsensusFailed(latestFinalizedRound, "Round not finalized or failed");
        }

        if (block.timestamp - data.finalizedAt > maxStaleness) {
            revert OracleStale(data.finalizedAt, block.timestamp, maxStaleness);
        }

        return (
            data.roundId,
            data.portfolioNavUsd,
            data.cfLossBps,
            data.riskTier,
            data.payoutRatioBps,
            data.finalizedAt
        );
    }

    function setMaxStaleness(uint256 _newMaxStaleness) external onlyAdmin {
        maxStaleness = _newMaxStaleness;
        emit StalenessWindowUpdated(_newMaxStaleness);
    }

    function getRoundReportCount(uint256 roundId) external view returns (uint256) {
        return _roundReports[roundId].length;
    }
}
