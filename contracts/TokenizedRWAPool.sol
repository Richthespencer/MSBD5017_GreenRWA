// SPDX-License-Identifier: MIT
pragma solidity ^0.8.34;

import "./MultiOracleHub.sol";

/**
 * @title TokenizedRWAPool
 * @notice Tokenized ESG RWA Fund Pool that automatically adjusts yield payouts
 * based on climate stress test results aggregated by MultiOracleHub.
 */
contract TokenizedRWAPool {
    // Custom Errors
    error InsufficientPoolBalance(uint256 available, uint256 required);
    error UnauthorizedCaller(address caller);
    error PoolPaused();
    error ZeroDeposit();
    error HumanInterventionNotPermitted(uint8 currentTier);
    error TimelockNotElapsed(uint256 unlockTime, uint256 currentTime);
    error InsufficientReserve(uint256 available, uint256 requested);
    error ProposalAlreadyExecuted(uint256 proposalId);

    struct ReserveProposal {
        address recipient;
        uint256 amount;
        string reason;
        uint256 executeAfter;
        bool executed;
    }

    // Events
    event YieldDistributed(
        uint256 indexed roundId,
        uint8 indexed riskTier,
        uint256 payoutRatioBps,
        uint256 totalPayout,
        uint256 emergencyReserveContribution
    );
    event EmergencyReserveFunded(uint256 amount);
    event PoolFunded(address indexed funder, uint256 amount);
    event EmergencyPauseToggled(bool isPaused);
    event ReserveSpendProposed(uint256 indexed proposalId, address indexed recipient, uint256 amount, uint256 executeAfter, string reason);
    event ReserveSpendExecuted(uint256 indexed proposalId, address indexed recipient, uint256 amount);

    // State Variables
    address public immutable owner;
    MultiOracleHub public oracleHub;

    uint256 public totalPoolShares;
    uint256 public baseDividendAmount;     // Target full baseline dividend per cycle
    uint256 public emergencyReserveBalance; // Accumulated buffer for repairs/downtime
    uint256 public totalDistributedYield;  // Cumulative yield paid out to investors

    uint8 public currentRiskTier = 1;      // Latest observed tier (1: Normal, 2: Moderate, 3: High)
    uint256 public lastPayoutRatioBps = 10000;
    uint256 public lastDistributedRound;

    bool public isPaused;
    uint256 public constant RESERVE_TIMELOCK = 12 hours;
    uint256 public nextProposalId;
    mapping(uint256 => ReserveProposal) public reserveProposals;

    mapping(address => uint256) public shareBalance;
    address[] public shareHolders;

    modifier onlyOwner() {
        if (msg.sender != owner) revert UnauthorizedCaller(msg.sender);
        _;
    }

    modifier whenNotPaused() {
        if (isPaused) revert PoolPaused();
        _;
    }

    constructor(
        address _oracleHubAddress,
        uint256 _baseDividendAmount
    ) payable {
        owner = msg.sender;
        oracleHub = MultiOracleHub(_oracleHubAddress);
        baseDividendAmount = _baseDividendAmount;
    }

    /**
     * @notice Funds the pool contract with ETH for paying yield.
     */
    function fundPool() external payable {
        if (msg.value == 0) revert ZeroDeposit();
        emit PoolFunded(msg.sender, msg.value);
    }

    /**
     * @notice Registers shareholder balances (simplified cap table for demo).
     */
    function assignShares(address investor, uint256 shares) external onlyOwner {
        if (shareBalance[investor] == 0 && shares > 0) {
            shareHolders.push(investor);
        }
        totalPoolShares = totalPoolShares - shareBalance[investor] + shares;
        shareBalance[investor] = shares;
    }

    /**
     * @notice Consumes latest Oracle consensus and distributes adjusted yield dividend.
     * Automatically adjusts payouts based on the climate stress rating.
     */
    function distributeYield() external whenNotPaused returns (uint256 actualPayout, uint256 reserveCut) {
        // Query the Oracle Hub.
        // Will revert automatically if consensus is missing, disputed, or stale.
        (
            uint256 roundId,
            ,
            ,
            uint8 riskTier,
            uint256 payoutRatioBps,
            
        ) = oracleHub.getLatestConsensus();

        require(roundId > lastDistributedRound, "Round already processed");

        // Payout rule:
        // actualPayout = (baseDividendAmount * payoutRatioBps) / 10000
        // Remainder goes to emergency repair reserve fund
        actualPayout = (baseDividendAmount * payoutRatioBps) / 10000;
        reserveCut = baseDividendAmount - actualPayout;

        if (address(this).balance < baseDividendAmount) {
            revert InsufficientPoolBalance(address(this).balance, baseDividendAmount);
        }

        currentRiskTier = riskTier;
        lastPayoutRatioBps = payoutRatioBps;
        lastDistributedRound = roundId;
        emergencyReserveBalance += reserveCut;
        totalDistributedYield += actualPayout;

        // Distribute proportionally to shareholders
        if (totalPoolShares > 0 && actualPayout > 0) {
            for (uint256 i = 0; i < shareHolders.length; i++) {
                address holder = shareHolders[i];
                uint256 holderShares = shareBalance[holder];
                if (holderShares > 0) {
                    uint256 holderPayout = (actualPayout * holderShares) / totalPoolShares;
                    (bool sent, ) = holder.call{value: holderPayout}("");
                    require(sent, "Payout transfer failed");
                }
            }
        }

        emit YieldDistributed(roundId, riskTier, payoutRatioBps, actualPayout, reserveCut);
        return (actualPayout, reserveCut);
    }

    /**
     * @notice Updates the base target dividend amount.
     */
    function setBaseDividend(uint256 _newBase) external onlyOwner {
        baseDividendAmount = _newBase;
    }

    /**
     * @notice Zone 2/3 Bounded DAO/Multi-Sig Reserve Governance:
     * Proposes spending from emergencyReserveBalance strictly during Tier 3 stress or Pause.
     * Blocked during normal Tier 1-2 operation (Zone 1 = zero human override).
     */
    function proposeReserveSpend(
        address recipient,
        uint256 amount,
        string calldata reason
    ) external onlyOwner returns (uint256 proposalId) {
        if (currentRiskTier < 3 && !isPaused) {
            revert HumanInterventionNotPermitted(currentRiskTier);
        }
        if (amount == 0 || amount > emergencyReserveBalance) {
            revert InsufficientReserve(emergencyReserveBalance, amount);
        }
        proposalId = nextProposalId++;
        uint256 unlockTime = block.timestamp + RESERVE_TIMELOCK;
        reserveProposals[proposalId] = ReserveProposal({
            recipient: recipient,
            amount: amount,
            reason: reason,
            executeAfter: unlockTime,
            executed: false
        });
        emit ReserveSpendProposed(proposalId, recipient, amount, unlockTime, reason);
    }

    /**
     * @notice Executes a timelocked emergency reserve withdrawal for verified disaster repairs.
     */
    function executeReserveSpend(uint256 proposalId) external onlyOwner {
        ReserveProposal storage prop = reserveProposals[proposalId];
        if (prop.executed) revert ProposalAlreadyExecuted(proposalId);
        if (block.timestamp < prop.executeAfter) {
            revert TimelockNotElapsed(prop.executeAfter, block.timestamp);
        }
        if (prop.amount > emergencyReserveBalance) {
            revert InsufficientReserve(emergencyReserveBalance, prop.amount);
        }
        prop.executed = true;
        emergencyReserveBalance -= prop.amount;
        (bool sent, ) = prop.recipient.call{value: prop.amount}("");
        require(sent, "Reserve transfer failed");
        emit ReserveSpendExecuted(proposalId, prop.recipient, prop.amount);
    }

    /**
     * @notice Emergency governance pause (Zone 3: Black Swan / Regulatory Freeze).
     */
    function togglePause() external onlyOwner {
        isPaused = !isPaused;
        emit EmergencyPauseToggled(isPaused);
    }

    receive() external payable {
        emit PoolFunded(msg.sender, msg.value);
    }
}
